# 后台任务设计

> 状态：**v2 已实现：主方案为「提交即回执 + 完成通知」（通知型）**；
> 原 v1「挂起型」保留为 `background_bash_wait` 可选变体。
> 见文末「§15 实现落点」与「§16 v2 改版」。

## 1. 问题

长耗时的 bash / 构建 / 测试与批量文件处理，会让 agent 的一个回合同步阻塞在工具上：
`core/agent.py` 的 `_events` 内联 `_execute`；`interfaces/web` 的 SSE 在 `done` 后立即关闭。
需要一个「后台任务」：提交后立刻让出回合，任务完成后再把结果交回 agent、**自动续跑**。

## 2. 目标 / 非目标

- 目标：**挂起型**工具调用——任务完成后用**同一个 `tool_call_id`** 的 `ToolResponse` 续跑；
  **重启不丢**（未完成任务、未消费的续跑可恢复）；单用户、单机。
- 非目标：多用户 / 多机 / 多 worker 调度；精确一次（exactly-once）语义。

## 3. 不变量（必须守住）

1. 每 session 一把 `session.lock`：同一时刻只允许一个回合写该会话。
2. `manager.save` 是整份 history 的覆盖写、只在回合边界落盘 → 崩溃后回到上一个快照，可安全重放。
3. `SessionManager` 的会话缓存是进程内的、要求 uvicorn 单 worker → **续跑只能在 web 进程做**。
4. core 不做 I/O（纯领域核心）→ 挂起调度通过**端口**注入，不直接碰 SQLite。
5. 读接口走快照、不加锁 → 挂起/续跑期间 `GET /messages` 仍可读。
6. `CancelToken` 能贯穿到工具（`bash` 靠 `register` 杀进程组）。
7. `pre_bash` / `post_bash` 钩子、安全边界与 `bash` 一致。

## 4. 决策（ADR 摘要）

| # | 决策 | 说明 |
|---|---|---|
| D1 | **挂起型工具调用** | `background_bash` 的 tool_call 不立即返回 → 回合挂起 → 完成后用同一 `tool_call_id` 补一条 `ToolResponse`，从挂起点恢复 |
| D2 | **本地常驻 worker 进程 + SQLite 租约队列** | 单机、零新依赖；web 仍单 worker；两边共用同一个 `sessions.db` |
| D3 | **at-least-once + 任务幂等** | 崩溃/租约过期可能重跑一次；批量任务写 checkpoint |
| D4 | **不引入 Redis / Celery 等外部组件** | 单用户、无多机诉求 |

### 放弃的备选

- 进程内线程：web 一重启，线程与在跑任务就没了（不满足「重启不丢」）。
- 脱离的子进程（`start_new_session` + pid/退出码文件）：OS 相关、PID 复用、脆。
- 通知事件型（新增 `NotificationMessage`）：要改消息类型全链路；挂起型复用现有 `ToolResponse` schema。
- 外部队列（arq / RQ / Celery + Redis）：单用户单机不值得引 broker。

## 5. 数据模型（SQLite，新增表）

```sql
CREATE TABLE IF NOT EXISTS background_tasks (
    task_id        TEXT PRIMARY KEY,
    session_id     TEXT NOT NULL,
    tool_call_id   TEXT NOT NULL,      -- 挂起的那次调用，用于回填 ToolResponse
    command        TEXT NOT NULL,
    timeout        REAL,
    status         TEXT NOT NULL DEFAULT 'queued',  -- queued|running|succeeded|failed|cancelled
    attempt        INTEGER NOT NULL DEFAULT 0,
    worker_id      TEXT,
    lease_until    TEXT,               -- 心跳续租；过期 = worker 已死
    exit_code      INTEGER,
    output_path    TEXT,               -- 全量输出落文件
    output_preview TEXT,               -- 注入上下文的截断摘要
    created_at     TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at     TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS task_continuations (
    task_id      TEXT PRIMARY KEY,     -- 1:1 对应 background_tasks
    session_id   TEXT NOT NULL,
    tool_call_id TEXT NOT NULL,
    state        TEXT NOT NULL DEFAULT 'pending',  -- pending|resumed|continued|abandoned
    created_at   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
```

## 6. 生命周期

```
background_tasks.status:  queued ──claim──▶ running ──▶ succeeded | failed | cancelled
task_continuations.state: pending ──CAS──▶ resumed ──▶ continued
```

- 领取用原子 `UPDATE ... WHERE status='queued' ... RETURNING ...`（`attempt += 1`）；
  `worker_id` + `lease_until`（心跳约 10s，租约 30s）。
- 任务到终态后 `task_continuations.state` 仍为 `pending`，等 web 进程做续跑。

## 7. 挂起协议

1. `Agent._execute` 遇到 `deferred=True` 的工具：不做 I/O，调注入的 `DeferredTaskPort.schedule(...)`
   （返回 `task_id`）→ 抛 `SuspendTurn(task_id, tool_call_id)`。
2. `_events` 捕获：不填 `ToolResponse`，当前 assistant 消息的 tool_calls 保持未应答 →
   yield 新事件 `TaskSuspended` → 回合结束（`done` 带 `suspended: true`）。
3. 记「挂起态」：该 session 存在 pending 的 `task_continuations`（用于挡新回合）。
4. 任务终态后，web：拿 `session.lock` → 追加 `ToolResponse(tool_call_id=..., content=摘要)`
   → 调 `Agent.resume()`（**不再追加 UserMessage**，直接继续 while 循环）→ 产出后续事件。
5. 续跑回合可能再次调用 `background_bash` → 递归。

要点：

- **挂起期间同一会话不接受新的用户消息**（拒绝并提示/排队）；其它会话不受影响。
- 一条 assistant 消息含多个 tool_call：记 `next_index` 到 continuation；已执行的保留，恢复后从断点继续。
- 接口变更：`RunEvent` 增 `TaskSuspended(task_id, tool_call_id)`；`Agent.resume(...)`；
  core 端口 `DeferredTaskPort`（测试用假实现）。

## 8. 启动对账 / 崩溃恢复

- worker 启动：`status='running' AND lease_until < now` → `attempt < MAX` 则重授为 `queued`，否则 `failed`。
- worker 启动：`queued` 正常领取。
- web 启动：`task_continuations.state='pending'` 且 task 已终态 → 发起续跑；
  `resumed` 但上次没落完盘 → 从上一个快照重放（`save` 全量覆盖，安全）。
- web 发现 pending 但 task 仍 running → 等。

## 9. 并发 / 取消 / 超时

- web 用 `session.lock` 串行续跑；多条就绪 continuation 按完成时间 FIFO（可合并）。
- 挂起后 `session.lock` 已释放（不占锁），但该 session 被标记为「有挂起回合」。
- worker 并发上限可配（默认 1–2）；队列 FIFO。
- 取消：用户停止 → `CancelToken` → 把 task 标 `cancelled`，续跑回填「已取消」。
- 超时：task 自带 `timeout` → 超时按 `failed`（timeout）回填。

## 10. 输出与上下文

- 全量输出写 `~/.mini-agent/tasks/<task_id>.log`；`output_preview` 截断（沿用 `bash` 的 30k 量级）。
- `ToolResponse` 内容：状态、exit code、截断输出 +「完整输出见 path，可 read_file」。
- token 用量自然随历史重算（沿用 `context_usage`）。

## 11. 安全

- 与 `bash` 同权限、无沙箱；继续走 `pre_bash` / `post_bash` 钩子与 `shell_environment_policy`；
  工作目录 = 该会话工作区 root。

## 12. 前端 / 投递

- `TaskSuspended` 事件让前端显示「已在后台运行，完成后自动继续」。
- 续跑不属于原来的 SSE（已关闭）→ v1：前端轮询 `GET /sessions/{id}`（`updated_at` / 新字段
  `pending_task`），变化后拉 `GET /sessions/{id}/messages`；v2：加 `GET /sessions/{id}/events` 订阅推送。

## 13. 待定 / 后续

- UI 投递：v1 轮询（建议），v2 长连。
- worker 启动方式：独立 `mini-agent-worker` 命令（建议）vs `mini-agent-web --with-worker`。
- 并发上限默认值、任务/通知保留期。
- 挂起期间同会话的新用户消息：默认拒绝并提示（建议）。

## 14. 实施切分（建议顺序）

1. core：`DeferredTaskPort` + `SuspendTurn` + `resume` + `TaskSuspended` 事件
2. storage：`background_tasks` / `task_continuations` 表 + 迁移
3. tools：`background_bash`
4. web：pending continuation 续跑 + 启动对账
5. worker：claim / heartbeat / 对账
6. 前端：`TaskSuspended` 展示 + 轮询

## 15. 实现落点（v1）

- core：`core/events.py` `TaskSuspended`；`core/agent.py` 的 `DeferredTaskPort`、
  `Agent.set_deferred_task_port`、`Agent.resume`（挂起 / 续跑）
- tools：`tools/background.py` 的 `BackgroundBashTool`（`deferred=True`），
  `default_registry` 已注册
- storage：`storage/sqlite.py` 的 `background_tasks` / `task_continuations` 表与
  claim / lease / finish / continuation 方法
- web：`interfaces/web/tasks.py` 的 `SessionTaskPort` / `continuation_content` /
  `start_continuation_loop`；`interfaces/web/sessions.py` 的
  `process_task_continuations`；`interfaces/web/app.py` 的 `/sessions/{id}/tasks`、
  `/sessions/{id}/status`、`/tasks/{id}`、`/tasks/{id}/cancel` 等端点
- worker：`interfaces/worker.py` 的 `BackgroundTaskWorker`，入口 `mini-agent-worker`
- 前端：`web/js/chat/stream.js` 的 `task_suspended` 分支、`session.js` 的
  `pollTaskContinuation`
- 测试：`tests/test_background_tasks.py`

## 16. v2 改版：通知型为主（已实现）

**为什么改**：挂起型把同一条 assistant 消息的多个 tool_call 绑在一起，必须**全部**
有 `ToolResponse` 才能再调模型 → 一个慢任务就堵住所有结果，且挂起期间会话无法再
发消息。要多任务/并发/"谁先完成谁先回"都不合适。

**改后的模型（通知型）**：

- `background_bash` 不再是挂起型：调用后**立即**回 `ToolResponse` 回执（含 task_id，
  `agent.py` 同时 yield 新事件 `TaskSubmitted`）→ 原回合照常结束；可一次提交多个、
  会话可继续发消息（不再有 409）。
- 任务到终态 → `SessionManager.process_task_continuations` 把一条 `NotificationMessage`
  追加进 history → `Agent.notify(content)` **起一个新的通知回合**（不追加 user 消息）→
  模型看到结果继续。**每个完成各自一个回合，谁先完成谁先回**，不等其它任务。
- 新消息类型 `NotificationMessage`（`core/messages.py` 的 `ContextType` 加
  `"notification"`）；`providers/openai.py` 把它映射成带 `[系统通知]` 前缀的 user 角色
  内容；`_render_transcript`/`_split_turns` 要认它；`first_user_text` 不受影响
  （只认 `UserMessage`）；前端 `renderHistory` 用系统气泡渲染。
- `task_continuations` 新增 `kind` 列：`notify`（默认，通知型）/ `resume`（挂起型）。
  `process_task_continuations` 按 kind 分派：notify → `agent.notify(text)`；
  resume → `agent.resume(tool_call_id, text)`。
- 挂起型保留为 `background_bash_wait`（`deferred=True`）的**可选变体**，适用「必须
  等这个结果才继续」的单次等待；其 `TaskSuspended`/`Agent.resume` 机制原样保留。
- 前端：`stream.js` 新增 `task_submitted` 分支（起 `pollTaskContinuation` 轮询
  `/sessions/{id}/status` 直到 `pending_continuation=false` 后 `openSession` 重载）。
