# 架构评审：结构与代码异味

> 状态：评审稿（只记录问题与建议，未改代码）。
> 范围：`src/mini_agent`，见下「证据」中的文件行号（按当前 master）。

## 结论摘要

分层意图（`interfaces → bootstrap → core`）本身是清楚的，但这几轮功能叠加后，
边界被一点点撑破，形成一条连锁：**端口膨胀 → 服务膨胀 → 状态分裂 → 并发靠约定**。

| # | 问题 | 主要位置 | 严重度 | 方向 |
| --- | --- | --- | --- | --- |
| A1 | `HistoryStore` 端口膨胀成 28 个方法的「大杂烩」 | `core/history.py:39` | 高 | 按职责拆端口 |
| A2 | `SessionManager` 45 方法 / 635 行的上帝对象 | `interfaces/web/sessions.py:74` | 高 | 按职责拆服务 |
| A3 | 权威状态一半在进程内，被锁死单 worker | `interfaces/web/sessions.py:90-94` | 高 | 待发消息落库、租约化 |
| A4 | 手写并发，锁纪律全靠注释约定 | `app.py:_stream_sse`、`core/agent.py:201` | 高 | 每会话单执行者 |
| A5 | 双轨后台任务 + 从历史反推的隐性状态机 | `core/agent.py:375-455,592` | 中高 | 统一 TaskTool、显式状态 |
| A6 | 一个回合不是事务 | `sessions.py:199-235` | 中 | 快照/回滚 + 版本校验 |
| A7 | 分层约束没有自动检查，例外已出现 | `core/agent.py:11`、`sessions.py:25` | 中 | 加 import 架构测试 |

---

## A1 `HistoryStore` 端口膨胀

**证据**

- `core/history.py:39` 的 `HistoryStore(Protocol)` 定义了 **28 个方法**，至少混了五类职责：
  1. 会话历史：`load` / `save`
  2. 会话元数据：`get_title` / `set_title` / `exists` / `list_sessions` / `delete`
  3. 工作区：`list_workspaces` / `get_workspace` / `create_workspace` / `rename_workspace` / `delete_workspace` / `get_session_workspace` / `set_session_workspace`
  4. 后台任务队列：`create_background_task` / `claim_background_task` / `renew_background_task_lease` / `requeue_expired_background_tasks` / `finish_background_task` / `cancel_background_task` …
  5. 续跑状态机：`list_ready_continuations` / `claim_task_continuation` / `set_task_continuation_state` / `reset_resumed_continuations` / `has_pending_continuation`
- `core/` 的定位是「端口最小、不做 I/O」，现在却要在端口里写 `worker_id` / `lease_seconds` / `attempt` 这些基础设施词汇。
- 每个实现都要把 28 个方法抄一遍。`InMemoryHistoryStore` 已经在手工复刻 SQLite 版的租约语义（`time.monotonic` vs `datetime('now')`），两份容易漂移。

**为什么是问题**：接口隔离原则被破坏，任何新存储实现都要实现一整套无关能力；核心层的边界概念被基础设施语义污染；实现间语义无法用一份契约测试约束。

**方向**：拆成 4 个窄端口，`SqliteHistoryStore` 仍是一个类，可以同时实现它们：

- `HistoryStore`：`load` / `save`（core 最小端口）
- `SessionMetaStore`：title / list / exists / delete
- `WorkspaceStore`：workspace CRUD
- `TaskQueue` + `ContinuationStore`：任务租约队列与续跑状态机（可放新文件 `core/tasks.py`）

调用方按需只依赖一个端口；给两份实现写一份共享的契约测试。

## A2 `SessionManager` 上帝对象

**证据**

- `interfaces/web/sessions.py:74` 的 `SessionManager` 有 45 个方法、635 行，至少承担：
  会话缓存 + `threading.Lock`、workspace CRUD（`browse_directories` 就有 ~100 行）、
  目录浏览器、标题生成（还自建线程 + 独立 `ChatModel` 缓存）、挂起期间消息排队、续跑。
- 一个文件同时 import 了 `bootstrap` / `providers` / `tools` / `tasks`（`sessions.py:18,25`），
  并在 `_get_title_model`（`sessions.py:545`）里直接 `OpenAICompatibleModel(...)`（`sessions.py:561`），跳过 `build_model` 的 provider 校验与窗口解析。
- 无单测可以直接构造它（要注入 fake store + fake factory + model_builder）。

**方向**：按职责切小并组合，`SessionManager` 留成薄的 façade 保持调用方不变：

- `SessionRegistry`：`_sessions` 缓存 + 锁 + `get` / `save` / `delete`
- `WorkspaceService`：workspace CRUD + `browse_directories`
- `TitleService`：标题模型、`ensure_title_isolated` / `schedule_title`
- `ContinuationRunner`：`process_task_continuations` / `queue_message` / `_drain_queued_messages`

## A3 状态一半在内存，单 worker 硬约束

**证据**

- `_sessions` 和 `_queued_messages` 都是进程内 dict（`sessions.py:90-94`）；README 写了
  「会话表缓存在进程内，因此保持 **单 worker**」（`interfaces/web/README.md:122`）。
- `_queued_messages` 不落盘：挂起期间已经回执（`queued=true` / `queued` 事件）的消息，
  进程一重启就消失，永远不会被送出。
- `session.lock` 是 `threading.Lock`，只在进程内有效。开两个 uvicorn worker 会变成
  两份缓存、两个 Agent、两次覆盖写（`save` 是整份覆盖），锁根本管不到。
- 续跑只在 web 进程的守护线程里跑（`tasks.py:72 start_continuation_loop`）：
  web 不在就没人续跑，worker 只是执行。
- `delete(session_id)` 也不清 `_queued_messages`（内存残留）。

**方向**：把「待发消息」落成 SQLite 表（`pending_messages(session_id, seq, payload, state)`），
会话级 `session_leases` 做跨进程权威锁；`_sessions` 只是缓存，可丢可重建（目前已是"丢了可以从 store 恢复"，
把「只有内存那份才是真的」的字段先拆出去）。

## A4 手写并发，锁纪律靠注释

**证据**

- 四种执行体：SSE 每请求一个后台线程 + `asyncio.Queue` 桥（`app.py:_stream_sse`）、
  续跑轮询线程（`tasks.py:72`）、每题标题一个 `threading.Thread`（`sessions.py:524`）、
  worker 子进程。
- `session.lock` 是普通的非重入 `threading.Lock`，**谁该加锁完全靠约定**：
  路由里 `with session.lock:` 手写（`send_message` / `compact_session` /
  `update_session_settings` / `regenerate_session_title`），manager 里 `reset` /
  `process_task_continuations` / `_drain_queued_messages` 也自己加。
- 读接口故意不加锁，直接读 `agent.context_usage()`；而 `_context_tokens` 与
  `_context_tokens_len` 是两个**分开赋值**的字段（`core/agent.py:363-364`），
  `_current_context_tokens`（`agent.py:197-206`）可能读到不配对的值（撕裂读）。
- `history` 的快照是 `list(self._history)` 浅拷贝，消息对象仍是共享的。

**方向**：把「一个 session 一个串行执行者」做成显式抽象（per-session actor /
单线程 executor / 队列），所有 `run` / `resume` / `notify` / `compact` / `reset`
都提交给它；`session.lock` 不再暴露给路由。只读统一走不可变快照。
`context_usage` 的读取改成一次取一个不可变 tuple / 对象，避免撕裂。

## A5 双轨后台任务 + 隐性状态机

**证据**

- `Tool.deferred` 与 `Tool.schedules_task` 两个互斥的 ClassVar（`tools/base.py:20,23`），
  `_handle_tool_requests`（`core/agent.py:375`）里有两段几乎一模一样的 schedule 代码
  （~398-419 与 ~420-455），只是之后走 `TaskSuspended` 还是 `TaskSubmitted` + 回执。
- 「有没有未应答的 tool_call」不是显式状态，而是 `_unanswered_tool_requests()`
  （`agent.py:592`）倒扫 `_history` 推出来的；`has_unanswered_tool_requests()` 被
  Web 路由、`_drain_queued_messages` 反复调用。
- 最近三个 commit 就是在这条路上打补丁（先 409 拒收 → 再改成排队）：状态分散在
  `task_continuations.state`、`_queued_messages`、`background_tasks.status` 和
  历史结构里，没有单点真相。
- 两个具体裂缝：`POST /sessions/{id}/tasks/continue` 接了 `session_id` 却调全局
  `process_task_continuations()`（`app.py:775`，会处理**所有**会话）；而
  `process_task_continuations` 是单线程串行，A 会话的长续跑会挡住 B 会话。

**方向**：合成一个 `TaskTool` 概念（`task_mode: notify | resume`）走同一条调度路径；
把"挂起 / 未应答"变成 session 上的显式状态（可持久化），不再从消息序列反推。
续跑改成按会话派发（per-session 任务），不要一个线程串行全库。

## A6 一个回合不是事务

**证据**

- `manager.save` 是整份 `agent.history` 覆盖写（`sqlite.py:136`），只在回合末尾调用。
- `process_task_continuations`（`sessions.py:199`）异常时把 continuation 置回 `pending`，
  但 `agent.resume` / `agent.notify` 已经直接 append 过内存 `_history`
  （`agent.py:551,566`）→ 重试再 append 一次，重复。
- 没有版本号 / CAS：两个进程同时写 `save` 是 last-write-wins。
- 文档接受 at-least-once（"任务需幂等"），但**消息层**的重复没人管。

**方向**：每回合记一个 `turn_id` + `before_len`，异常时截回 `before_len`；
`save` 加 `expected_len` 的乐观校验（`UPDATE ... WHERE json_array_length(messages)=?`）。
或做 write-ahead 的回合快照。

## A7 分层约束只靠文档，例外已出现

**证据**

- `core/agent.py:11` 直接 `from ..tools import ToolRegistry`（文档写明是"唯一例外"）。
- `interfaces/web/sessions.py:25` import `...providers`，并在 `sessions.py:561` 直接
  构造 `OpenAICompatibleModel`。
- `core/config.py` ↔ `core/trust.py` 靠函数内延迟 import 躲导入环（`trust.py:23`）。
- 没有任何测试/工具检查依赖方向（跑 ruff 全绿、299 tests 全过）。

**方向**：加一个小的 import 检查测试（或 import-linter / tach 配置）把
`core` 不许 import 的模块写死；`home_dir` 挪到更底层的模块。

---

## 建议的重构路线（每阶段可独立合并，测试常绿）

0. **先修洞**（小、无争议，**已实施**）：`continue_session_tasks` 按 `session_id` 过滤；
   `delete` / `delete_workspace` 清 `_queued_messages`；补最薄的回归测试
   （`tests/test_background_tasks.py` 新增 4 条）。
1. **端口拆分**（A1，**已实施**）：`HistoryStore` 只留 `load` / `save`；新增 `SessionMetaStore`、
   `WorkspaceStore`（`core/history.py`）与 `TaskQueue`、`ContinuationStore`（`core/tasks.py`）；
   `SessionStore` 为过渡期组合别名。契约测试见 `tests/test_store_ports.py`。
2. **拆 `SessionManager`**（A2，**已实施**）：拆出 `SessionRegistry`（`session_registry.py`）、
   `WorkspaceService`（`workspace_service.py`）、`TitleService`（`title_service.py`）与
   `ContinuationRunner`（`continuation.py`）；`sessions.py` 的 `SessionManager` 只留薄 façade 委托。
3. **状态收敛**（A3 + A4，**部分实施**）：待发消息落 `pending_messages` 表（`PendingMessageStore` 端口）
   —— 重启不丢；`Agent.context_usage` 的真实用量+历史长度合并为单个 tuple 快照；会话锁收口为
   `SessionManager.locked(session_id)` 上下文，路由不再直接摸 `session.lock`。
   **未做**：真正的 per-session 单执行者（actor）化、跨进程会话租约。
4. **统一任务模型 + 回合事务**（A5 + A6，**已实施**）：`Tool.task_mode`（`notify`/`resume`）
   统一旧的 `deferred` / `schedules_task` 双 ClassVar，`_handle_tool_requests` 两段重复调度代码
   合并为一条路径；新增 `has_suspended_turn` 显式持久化状态判断（app 改用它，不再扫历史）；
   `Agent._guarded_events` 做回合级事务，普通异常回滚本回合 history + 用量快照。
   **后续补充**：`save` 的乐观并发版本校验（compare-and-swap）已实施——`session_history.revision`
   列 + `VersionedHistoryStore`（`get_revision` / `save_if_revision`）/ `SessionRegistry.save` 带 revision 做 CAS；
   不匹配抛 `StaleSessionError`。
5. **上架构测试**（A7，**已实施**）：`tests/test_architecture.py` 4 条——分层依赖方向
   （越层即失败）、`core` 只 import 标准库/core、模块级 import 无环、`core/__init__.py` 不 re-export。

## 验收基线

- `uv run pytest -q`：322 passed。
- `uv run ruff check .`：All checks passed（复杂度门禁已开：C90 / PLR0912 / PLR0915）。
- CI 覆盖率下限 85%。
