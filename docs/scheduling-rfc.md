# 会话 Turn 调度重设计（RFC）

状态：草案 · 2026-12-14
相关：`src/mini_agent/interfaces/web/{continuation,tasks,sessions}.py`、`src/mini_agent/core/agent.py`

## 1. 背景

2026-12-14 的 `0a557c…` 事故：同一会话的 `background_bash`（notify）与
`background_bash_wait`（resume）两个续跑项同时就绪，续跑线程按
`t.updated_at, task_id` 先处理了 notify。该会话当时还挂着一个未应答的
`background_bash_wait` tool_call，`Agent.notify()` 把 `NotificationMessage`
直接接在 `assistant(tool_calls)` 后面，provider 400；异常后又没有回滚内存
history，每 0.5s 重试一次、永不停 —— 会话进入无限重试。

这次事故暴露的不是一个 `if` 的疏漏，而是「任务完成之后怎么把结果送回对话」
这一层根本没有调度器：三个地方各管一段（worker 的 `background_tasks` 队列、
web 的 `start_continuation_loop` 全表扫描、app 里几处 `has_suspended_turn`
判断），没有单一事实源。

## 2. 现状的问题（按严重度）

1. **「挂起」有两套事实来源。** `has_suspended_turn()` 看
   `task_continuations(kind=resume, state∈pending/resumed)`；
   `Agent.has_unanswered_tool_requests()` 扫描 message 列表反推。调用方
   （`send_message`、`_events`、`notify`、`process_task_continuations`）各查各的，
   漏一处就 400。
2. **续跑调度是全局单线程轮询。** `start_continuation_loop` 一个线程每 0.5s
   `list_ready_continuations()` 全表扫、逐条 `process_task_continuations` 串行
   跑完整轮模型循环 → 一个会话的长续跑挡住所有会话（与「跨会话并行生成」相悖）；
   且只在 web 进程内，无租约，`resumed` 只能靠启动时 `reset_resumed_continuations`
   一次性对账。
3. **一次续跑不是事务也不幂等。** `save()` 与 `set_task_continuation_state
   (…, 'continued')` 是两笔独立写；中间崩掉就重放。没有 turn_id / 幂等键。
4. **失败没有出口。** `task_continuations` 只有 `pending|resumed|continued`，
   无 attempt / next_retry / last_error / dead-letter；`except Exception` 一律置回
   pending → 0.5s 后重试，无限自旋。
5. **同会话多个 ready 续跑项之间没有依赖/排序约束。** notify / resume 的合法性
   取决于会话是否还有未应答 tool_call，但 `list_ready_continuations` 只按时间、
   task_id 排。
6. **状态靠手搬。** `background_tasks` / `task_continuations` / `pending_messages`
   / `session_history` 四张表没有 FK / 事务联动 / schema 级状态约束。

## 3. 核心概念：被调度的是 Turn

被调度、被串行化、被回滚、被重试的最小单位不是 task（任务执行），也不是
message，而是**一次会话 turn**：

- 一次 turn = 从「向 history 追加一条输入」开始，跑完 `Agent` 的整个
  `tool_calls → tool result → 再问模型` 循环，到落盘/提交为止。
  即现有 `Agent.run_stream()` / `Agent.resume()` / `Agent.notify()` 的一次调用。
- 它天然对应 `SessionRegistry.locked()` 的锁范围、`_guarded_events` 的
  `before_len` 回滚边界、`save()` 的提交单位。
- 有前提条件（eligibility）和状态跃迁：只在 turn 边界发生
  `idle → running → idle | suspended`。
- turn 的入口（`kind`）有三类：

| kind | 前提 | 输入 | 执行 |
| --- | --- | --- | --- |
| `user` | session `idle` | `UserMessage` | `Agent.run_stream` |
| `notify` | session `idle` | `NotificationMessage` | `Agent.notify` |
| `resume` | session `suspended(tool_call_id)` 且 id 匹配 | `ToolResponse` | `Agent.resume` |

`background_bash` 任务完成 → 生成一条 `notify` turn 入队；`background_bash_wait`
是一个挂起：提交后 session 进入 `suspended(tool_call_id)`，任务完成后生成匹配的
`resume` turn。**任务本身（执行）的调度仍在 worker 的 `background_tasks` 队列，
与 turn 调度分层。**

## 4. 会话状态机

```
                   ┌──────────────────────────────┐
                   v                              │
  ┌──────┐  取队首  ┌─────────┐  turn 结束 无挂起 ┌──────┐
  │ idle │ ───────> │ running │ ─────────────────> │ idle │
  └──────┘          └─────────┘                   └──────┘
     ^                  │ turn 里出现
     │                  │ TaskSuspended(tool_call_id)
     │                  v
     │            ┌─────────────┐  匹配 tool_call_id 的 resume turn
     └──────────  │ suspended   │ ────────────────────────────────
        resume 成功 └─────────────┘
        (回到 idle)
```

- `suspended` 时必须持久化 `awaiting_tool_call_id`。
- `running` 必须带 `lease_owner` + `lease_until`（崩溃可回收）。
- 状态只由 turn 执行器在单个数据库事务里改写；任何读方不再从 message 列表现场
  推导（`has_unanswered_tool_requests()` 只留给 Agent 内部断言用）。

## 5. 数据模型（提案）

不再需要 `task_continuations` / `pending_messages`。合并为一张 per-session
mailbox：

```sql
CREATE TABLE session_turns (
    turn_id      TEXT PRIMARY KEY,      -- 幂等键
    session_id   TEXT NOT NULL,
    seq          INTEGER NOT NULL,      -- 每 session 单调递增（accept 时分配）
    kind         TEXT NOT NULL,         -- 'user' | 'notify' | 'resume'
    payload      TEXT NOT NULL,         -- message+attachments / tool_call_id+content
    state        TEXT NOT NULL DEFAULT 'queued',  -- queued|running|done|failed|cancelled
    attempts     INTEGER NOT NULL DEFAULT 0,
    available_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, -- 退避用
    lease_owner  TEXT,
    lease_until  TEXT,
    last_error   TEXT,
    created_at   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(session_id, seq)
);

CREATE TABLE session_state (
    session_id           TEXT PRIMARY KEY,
    phase                TEXT NOT NULL CHECK (phase IN ('idle','running','suspended')),
    active_turn_id       TEXT,
    awaiting_tool_call_id TEXT,          -- phase='suspended' 时必填
    updated_at           TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- 同一 session 同时最多一个 running turn
CREATE UNIQUE INDEX IF NOT EXISTS session_turns_one_running
    ON session_turns(session_id) WHERE state = 'running';
```

## 6. 调度器

一个 dispatcher（web 进程内即可，多进程靠 lease 也安全）：

1. 取候选：每个 session 只看队首（`MIN(seq) WHERE state='queued' AND available_at<=now`），
   再和 `session_state.phase` 做 eligibility 判定：
   - `idle`：队首 kind ∈ {user, notify} → 可跑
   - `suspended(tc)`：队首 kind = resume 且 payload.tool_call_id = tc → 可跑
   - `running`：不可跑
   - 队首不 eligible 就整个 session 跳过（不越过它取后面的项，避免乱序）
2. `claim`：同一事务里 `state='running'`、`attempts+=1`、写 lease；`session_state.phase='running'`；
   落 `active_turn_id`。CAS 失败就继续。
3. 每个可跑 session 丢给该 session 的单飞执行器（线程池 / per-session actor）执行，
   **跨 session 并行、session 内串行**。长 turn 不再阻塞别会话。
4. 轮询用轮转游标 / 最近调度时间排序，保证跨 session 公平（无饥饿）。
5. `resume` 不靠优先级队列：在 `suspended` 阶段只有匹配的 resume eligible，其它项
   自然干等 —— 这就是「resume 优先」的正确实现：**eligibility 门控，而不是排序**。

## 7. 一次 turn 的事务协议

- 开始：记 `session_history.revision` 快照（已有 `VersionedHistoryStore`）。
- 成功：**单事务**写 `session_history`（带 revision CAS）+ `session_turns.state='done'`
  + `session_state`（idle 或 suspended）+ 释放 lease。要么全成，要么全不成。
- 失败：`Agent._guarded_events` 已保证内存 history 回滚到 `before_len`；然后
  `attempts += 1`、`last_error=...`、`available_at = now + backoff`、state 回 queued。
- 崩溃恢复：lease 过期回收该 turn；若 `session_history.revision` 已比快照前进
  → 视为已完成（幂等，不重放）；否则重新执行，重复发生的只是同 turn_id 的尝试。
- 幂等：`turn_id` 是唯一键；「append 消息 + 调模型」的副作用只属于这个 turn。

## 8. 失败与重试

- `attempts` 有上限（如 5）；指数退避封顶（0.5s → 1 → 2 → … → 30s）。
- 超限 → `state='failed'`（dead-letter），`last_error` 保留；UI 上该会话可显示
  「后台结果投递失败」而不是永远转圈。
- `session_state` 只能由 dispatcher 的合法迁移修改；读接口（`GET /status`）从它读。

## 9. 迁移（可加分阶段）

- Phase 0（已做，只止血）：`continuation.process_task_continuations` 跳过未应答
  session 的 notify；`Agent.notify` 加未应答守卫。
- Phase 1：加 `session_turns` / `session_state` 表；把 `task_continuations`
  pending 项和 `pending_messages` 回填成 turn；`start_continuation_loop` 改为
  dispatcher；旧表只读。
- Phase 2：删 `task_continuations` / `pending_messages` 及旧
  `process_task_continuations`；`has_suspended_turn` 改读 `session_state`。
- 每步可独立合并，测试常绿。

## 10. 备选方案

- **纯全局 FIFO**：不够。顺序应是「会话状态决定的 eligibility」而不是时间序
  （事故里 1ccb 创建更早却必须先跑 5336 的 resume）；全局单消费者还会队头阻塞。
- **按 task 为调度单位**：不行。task 只是干活/产出；「把结果写回对话」才是要
  争抢会话执行权的单位。
- **继续给现有 `process_task_continuations` 打补丁**：只会越补越多——当前已补
  到两处 guard。治本要把状态收进一个显式状态机。

## 11. 测试

- 状态机迁移表测试：idle 只能取 user/notify；suspended 只取匹配 resume；乱序
  入队不会越过队首；跨 session 并行、session 内单飞。
- 事故回放：本仓 `0a557c…` 的 turn 序列（5336 resume 先于 1ccb notify）应直接
  通过、`model.calls` 无 400 尝试。
- 崩溃注入：在 save 与状态提交之间 kill，重放不重复 append。
- 退避/上限/死信：连续异常 5 次后 state=failed 且 last_error 保留。

## 12. 进展

- 2026-12-14 Phase 1 骨架：`sqlite.py` 新增 `session_turns` / `session_state` 表与
  `enqueue_session_turn` / `claim_session_turn` / `set_session_turn_state` /
  `requeue_expired_session_turns` 等 API；`interfaces/web/turn_scheduler.py` 的
  `TurnScheduler`（按 session 状态做 eligibility、claim、失败退避、状态回落）；
  `core.tasks.TurnQueue` 端口；`tests/test_turn_scheduler.py` 3 条。
- 2026-12-14 Phase 1 续：`TurnScheduler.ingest_legacy_continuations()` /
  `ingest_legacy_pending_messages()` 把就绪的旧 `task_continuations` 与
  `pending_messages` 幂等回填成 `session_turns`；`start_continuation_loop` 在
  manager 有 `turn_scheduler` 时切到 `TurnScheduler.run_once()`（旧的
  `process_task_continuations` 留作回退）。`SessionManager` 持有 `turn_scheduler`，
  app 的 TaskSuspended 入口写 `session_state=suspended`；
  `has_suspended_turn` / `has_pending_continuation` 同步读新状态。
- 2026-12-14 Phase 2 起步：`TurnScheduler.run_once` 把本轮所有可跑会话先 claim
  再交给 `ThreadPoolExecutor` 并发执行（`max_concurrent_sessions` 可配）——跨
  session 并行、session 内串行；加 `test_scheduler_runs_different_sessions_in_parallel`。
- 2026-12-14 Phase 2 续：turn 成功提交改为单事务 `commit_session_turn`
  （`session_history` revision CAS + `session_turns.state='done'` +
  `session_state`）；`claim_session_turn` 记 `base_revision`，重试发现 revision
  已前进则幂等收尾不重放。加 `test_commit_session_turn_is_atomic_revision_cas`。
- 2026-12-14 Phase 2 收尾：`TurnScheduler.run_once(session_id=...)` 支持按会话过滤，
  `POST /sessions/{id}/tasks/continue` 改走它（无 `turn_scheduler` 时才回退旧
  `process_task_continuations`）。
- 2026-12-14 Phase 2 清理评估：新链路已接完（start_continuation_loop /
  /tasks/continue 都走 TurnScheduler）。**旧表/旧接口暂不物理删除**：30+ 条既有
  测试直接依赖 `task_continuations` / `pending_messages` 端口；而且
  `create_background_task` 仍在写 task_continuations，真要删需先给
  `background_tasks` 加 task_kind 并让完成后直接生成 session_turn。作为兼容层
  保留，标 deprecated。
- 2026-12-15 Phase 2 清理完成：`background_tasks` 增 `task_kind` 列；
  `TurnScheduler.materialize_finished_tasks()` 把终态任务物化为 `session_turns` 的
  notify / resume turn；挂起期用户消息改存 `session_turns` 的 user turn。
  删除 `task_continuations` / `pending_messages` 表、`ContinuationStore` /
  `PendingMessageStore` 端口与 `ContinuationRunner`；`has_suspended_turn` /
  `has_pending_continuation` 只读 `session_state` / `session_turns`。
