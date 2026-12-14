# core 核心层

`core/` 是 mini-agent 的领域层：消息、配置、事件、错误、模型/存储端口，以及
`Agent` 主循环。不依赖第三方包，不做 I/O。

## 硬性约束

- 只 import 标准库与 `core` 内部模块，禁止第三方依赖；与工具的耦合只用
  `agent.ToolCatalog` / `agent.ToolLike` 两个结构化 `Protocol`（不 import `tools` 实现层）。
- 禁止 `print` / `input` / 日志输出；I/O 属于接口层。
- 禁止模块级可变状态与 import 期的网络、文件副作用。
- 公开数据结构用 `@dataclass(kw_only=True)`；文件以
  `from __future__ import annotations` 开头。
- 可预期错误统一继承 `errors.MiniAgentError`。

## 模块

| 文件 | 职责 |
| --- | --- |
| `agent.py` | `Agent`：主循环 API（`run` / `run_stream` / `notify` / `resume` / `reset`）+ 设置与属性；持有 6 个职责分片与一份共享 `AgentState`（组合，不再继承） |
| `agent_state.py` | `AgentState`：六个职责分片共享的 Agent 状态（真实类型字段 + `append_message` / `truncate_history`）；`ToolCatalog` / `ToolLike` / `DeferredTaskPort` 端口 |
| `agent_loop.py` | `AgentLoop`：`run` / `run_stream` 入口、`_guarded_events` 回合事务、`_event_loop`、`resume` / `notify` |
| `agent_model_call.py` | `AgentModelCall`：`call_model` / `_stream_model`（流式 / 非流式 + cancel）与 `_noop` / `_chunk_to_event` |
| `agent_usage.py` | `AgentContextUsage`：`context_usage` / `_current_context_tokens` / `_tool_schema_tokens` |
| `agent_compaction.py` | `AgentCompaction`：`compact` / `_summarize`；模块级 `plain_completion`；`CompactResult` 与轮次切分/转写工具 |
| `agent_title.py` | `AgentTitle`：`first_user_text` / `suggest_title`；`build_title_prompt` / `clean_title` / `generate_title` |
| `agent_tool_exec.py` | `AgentToolExecution`：`handle_tool_requests`（串行 / 并行 / 挂起 / 通知）与 `task_mode` / `_execute` |
| `messages.py` | `Context`、`SystemMessage`、`UserMessage`、`AssistantMessage`、`ToolRequest`、`ToolResponse`、`SummaryMessage`、`NotificationMessage` |
| `model.py` | `ChatModel` / `StreamingChatModel` / `ReasoningEffortModel` 端口、`TextChunk` / `ReasoningChunk` / `MessageDone` |
| `events.py` | `TextDelta` / `ReasoningDelta` / `ToolCallStarted` / `ToolCallFinished` / `TaskSubmitted` / `TaskSuspended` / `RunFinished` |
| `tokens.py` | `estimate_tokens()` / `estimate_context_tokens()`、`TokenUsage` 与 `ContextUsage` |
| `history.py` | `HistoryStore` 最小端口、`SessionMetaStore`、`WorkspaceStore`、`VersionedHistoryStore`、`SessionStore` 组合端口、`SessionSummary`、`InMemoryHistoryStore` |
| `tasks.py` | `TaskQueue` / `TurnQueue` 端口（后台任务租约队列 + per-session turn mailbox） |
| `config.py` | TOML 加载、合并、环境变量覆盖与 `AGENTS.md` 项目指令 |
| `errors.py` | `MiniAgentError` / `ConfigError` / `StaleSessionError` |

## 端口

- `ToolCatalog.get(name)` / `schemas()` 与 `ToolLike`：Agent 需要的最小工具目录端口
  （结构化 `Protocol`，`tools.base.ToolRegistry` 结构满足它），core 不 import `tools`。
- `ChatModel.__call__(messages) -> AssistantMessage`：Agent 依赖的最小模型接口。
- `StreamingChatModel.stream(messages) -> Iterator[ModelEvent]`：可选流式接口；
  `Agent.run_stream` 检测到实现时优先使用。
- `ReasoningEffortModel.set_reasoning_effort(effort)`：可选接口，运行期切换思考
  强度；不实现时 `Agent` 只记录设置值。
- `ToolControlModel.set_tools_enabled(enabled)`：可选接口，压缩摘要时临时关闭
  工具，避免模型发起工具调用。
- `DeferredTaskPort.schedule(tool_call_id=..., tool_name=..., params=...) -> task_id`：
  后台任务调度端口，由接口层注入（`Agent.set_deferred_task_port`）。core 不做 I/O，
  只通过该端口把 `background_bash`（提交即回执）与 `background_bash_wait`（挂起型）
  的调用登记成后台任务。
- `HistoryStore.load(session_id)` / `save(session_id, history)`：覆盖式历史存储
  （最小核心端口）。会话元数据、工作区与后台任务各有窄端口：`SessionMetaStore`
  （`get_title` / `set_title` / `exists` / `list_sessions` / `delete`）、
  `WorkspaceStore`、`core.tasks.TaskQueue`（`create_background_task` /
  `claim_background_task` / …）与 `TurnQueue`（`session_turns` / `session_state`）。
  另有 `VersionedHistoryStore`（`get_revision` / `save_if_revision`）：乐观并发 CAS，
  写前对 revision；不匹配则 `StaleSessionError`。
  `SessionStore` 是过渡期给 `SessionManager` 用的组合别名（已含 `TurnQueue`）；
  调用方按需依赖窄端口。核心只定义端口，内存实现也在本层。

## 主循环语义

`run(message)` 与 `run_stream(message)` 共用同一套循环：

1. 追加 `UserMessage`。
2. 循环调用模型，追加 `AssistantMessage`；某次回复没有 `tool_calls` 即结束本轮。
3. 有 `tool_calls` 时逐个执行并追加 `ToolResponse`，进入下一轮。同一 assistant
   消息里的多个普通 tool call 用线程池并发执行（适配 DeepSeek-V4.1-Flash-1214 的
   并行工具调用）；挂起型 / 后台任务型工具仍按原串行路径调度。事件与历史顺序
   与请求顺序一致。

循环不设步数上限，终止方式只有两种：模型不再请求工具，或用户主动中断
（CLI 的 `Ctrl+C`、Web 断开连接）。中断由调用方控制，核心层不轮询取消信号。

`run_stream(message)` 语义与 `run` 一致，额外产出运行时事件；模型未实现 `stream`
时退化为一次性调用，整段文本作为一个 `text` 事件，事件序列保持一致。

工具执行（`_execute`）不会向调用方抛错：

- 未知工具 → 回传 `Unknown tool: <name>`。
- 工具异常 → 回传 `Tool '<name>' failed: <exc>`。
- 无论成功失败，都写入 `ToolResponse` 并继续循环。
- 中断（`Ctrl+C` 或生成器关闭）落在工具执行期间时，剩余调用会补写
  `INTERRUPTED_TOOL_RESULT` 占位结果，保证 `tool_calls` 与 `tool` 消息成对。

回合级事务：`run` / `run_stream` / `resume` / `notify` 的整个回合都包在
`Agent._guarded_events` 里；普通 `Exception` 会把本回合追加的历史与
`_context_usage_snapshot` 回滚。`Cancelled` 是 `BaseException`，不进 `except Exception`，
中断占位语义不变。

## 历史与恢复

- 构造 `Agent` 时丢弃历史中的旧 `system` 消息，以当前配置的 `system_prompt` 为准。
- `Agent.history` 返回列表快照（消息对象仍共享）；修改返回的列表不影响内部。
- `reset()` 只保留当前 `system` 消息。

## 后台任务与通知回合

- **提交即回执（通知型，主路径）**：`task_mode="notify"` 的工具（`background_bash`）在
  `handle_tool_requests` 里经 `DeferredTaskPort.schedule` 登记后立即得到 `task_id`，
  yield `TaskSubmitted` 并补一条 `ToolResponse` 回执（`Tool.submitted_ack(task_id)`），
  本回合照常继续。任务到终态后由接口层把 `NotificationMessage` 追加进历史并调用
  `Agent.notify(content)`——**不追加 UserMessage**，直接从模型调用开始新回合。
- **挂起型（`background_bash_wait`，可选变体）**：`task_mode="resume"` 的工具调用不填
  `ToolResponse`，yield `TaskSuspended(task_id, tool_call_id)` 结束本回合；
  `Agent.resume(tool_call_id, content)` 用同 `tool_call_id` 补 `ToolResponse`，
  从 `_unanswered_tool_requests()` 找到尚未应答的调用后继续主循环。
  `Agent.has_unanswered_tool_requests()` 为真时 `run` / `run_stream` 拒绝开新回合
  （抛 `MiniAgentError`），避免把 `UserMessage` 插到未应答的 `tool_calls` 之后；
  Web 层在挂起期间收到的新用户消息会排队（`SessionManager.queue_message`），续跑完成后
  由 `_drain_queued_messages` 自动逐条送出。
- `NotificationMessage` 的 `ContextType` 为 `"notification"`；`_split_turns` 把它当轮次
  边界，`_render_transcript` 记为 `[系统通知]`，`first_user_text()` 只认 `UserMessage`
  不受影响；provider 适配器（`providers/openai.py`）把它映射成带 `[系统通知]` 前缀的
  user 角色内容，前端用系统气泡渲染。
- 事件：`task_submitted`（`task_id`、`tool_call_id`、`tool_name`、`params`）与
  `task_suspended`（同字段）见下表；接口层可据此轮询会话状态并重载消息。

## 事件

| `type` | 字段 | 说明 |
| --- | --- | --- |
| `text` | `text` | 增量文本，拼接后即完整回复 |
| `reasoning` | `text` | 增量思考过程；不写入最终回复，也不持久化 |
| `tool_call` | `id`、`tool_name`、`params` | 开始执行工具 |
| `tool_result` | `id`、`content` | 工具执行结果 |
| `task_submitted` | `task_id`、`tool_call_id`、`tool_name`、`params` | 已把一次调用提交为后台任务（立即回执） |
| `task_suspended` | `task_id`、`tool_call_id`、`tool_name`、`params` | 挂起型工具调用：本回合挂起，完成后用同一 `tool_call_id` 续跑 |
| `done` | `message`、`usage` | 一轮结束，携带完整 assistant 消息与上下文用量 |

`ReasoningDelta` 只在 provider 返回 `reasoning_content`（DeepSeek 等）时出现，
用于展示思考过程；它不会进入 `AssistantMessage.content`。带工具调用时，
provider 适配器会把 `reasoning_content` 回传给模型（DeepSeek 的要求）。

`RunEvent.to_dict()` 可直接 JSON 化；`done` 的 `usage` 含 `tokens` / `limit` /
`percent`。Web 层额外定义了 `error` 事件，不属于核心事件。

## 上下文用量与压缩

- `Agent.context_usage()` 优先采用模型每次调用返回的真实用量（`TokenUsage` 的
  `prompt + completion`，约等于下一轮请求要发送的完整规模），仅在拿不到时退回
  `tokens.py` 的字符级启发式估算；估算只用于展示与判断，不参与计费。
- 真实用量与「产生它时的历史长度」绑定（存成一个不可变 tuple
  `_context_usage_snapshot`，一次赋值/读取，避免锁外读接口读到撕裂值），
  历史一旦变化（新增消息、压缩、重置）即失效并回退到估算，避免显示陈旧数字。
- 退回估算时会额外计入每次请求都会携带的工具 schema 开销，并让代码 / JSON
  中的标点符号按更接近真实分词的成本计，减少对代码类对话的严重低估。
- 上下文窗口总量（`limit`）的解析优先级：显式 `context_window` 配置 >
  provider `/models` 探测到的真实值 > 内置模型表（`MODEL_CONTEXT_WINDOWS`）>
  通用默认值。`Settings.context_window_explicit` 标记是否为显式配置；探测在
  组合根 `bootstrap.build_agent` 完成（core 不发起网络请求）。
- `Agent.compact(keep_recent=None)` 按用户消息切分轮次，把较早的轮次交给模型
  生成摘要，保留最近若干轮原文；工具调用与结果不会被拆开。
- 摘要存为 `SummaryMessage`，恢复历史时保留，发给模型时并入 system 消息，
  界面上则显示为“上下文已压缩”分隔线而不是用户发言。
- `Agent.set_reasoning_effort()` 归一化取值并下传给实现了
  `ReasoningEffortModel` 的模型。
- `Agent.suggest_title()` 根据首条用户消息生成简短标题，不改变会话历史；与摘要
  一样通过 `ToolControlModel` 临时关闭工具，纯文本返回后再清洗（去引号、限长）。
  首条消息过长时会先截断再命名，标题长度上限取自 `title_max_chars` 配置。
- `generate_title(model, first_user_text, max_chars)` 是**与会话解耦**的标题生成
  入口：只消费首条用户消息与一个模型，不读取任何 `Agent` 状态，供 Web 层在锁外用
  独立的无工具模型生成标题复用。

## 消息序列化

`Context.to_dict()` / `Context.from_dict()` 是与框架无关的序列化：assistant 额外
带 `tool_calls` 与非空 `reasoning_content`，tool 额外带 `tool_call_id`，
summary / notification 仅带内容，未知 `type` 抛 `ValueError`。`SqliteHistoryStore` 即按此 JSON 落盘。

## 测试

`tests/test_agent.py`、`test_model.py`、`test_stream.py`、`test_config.py`、
`test_history.py` 覆盖主循环、端口、事件与配置；`test_store_ports.py` 是存储端口契约
测试；`test_architecture.py` 强制分层依赖方向（AST 解析）。用假模型即可，不联网。
