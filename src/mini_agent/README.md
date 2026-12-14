# mini_agent 包导读

面向维护者与 agent 的内部文档。用户向说明见仓库根 [README](../../README.md)。

## 分层与依赖方向

依赖方向：`interfaces` → `bootstrap` → `core`。`providers` / `storage` 实现
`core` 定义的端口，由 `bootstrap` 或接口层注入。`core` 不反向依赖任何适配器，
接口层也不要复刻主循环。

- `core/`：领域层。消息、配置、事件、错误、端口与 `Agent` 主循环；
  不 import 第三方包、不做 I/O。
- `providers/`：模型端口实现，唯一 import `openai` 的地方。
- `storage/`：`HistoryStore` 的持久化实现。
- `tools/`：`Tool` 协议、注册表与内置工具。
- `bootstrap.py`：组合根，把配置、模型、工具装配成 `Agent`。
- `interfaces/`：CLI / Web / worker 等入口，只做 I/O 与协议适配。

## 公开门面

只有 `src/mini_agent/__init__.py` re-export 公开 API。包外代码统一使用
`from mini_agent import ...`；`core/__init__.py` 刻意不 re-export，避免出现
`mini_agent.X` 与 `mini_agent.core.X` 两套公开路径。

## 目录

| 路径 | 职责 |
| --- | --- |
| `__init__.py` | 唯一公开门面 |
| `__main__.py` | `python -m mini_agent`，转发到 CLI |
| `bootstrap.py` | 组合根 `build_agent()` |
| `core/` | 领域模型与主循环，见 [core/README](core/README.md) |
| `providers/` | 模型适配器 |
| `storage/` | 历史存储适配器 |
| `tools/` | 工具协议与内置工具，新增规范见 [tools/AGENTS.md](tools/AGENTS.md) |
| `interfaces/` | CLI / Web / worker 入口，见 [interfaces/README](interfaces/README.md) |

## 后台任务（跨层）

- `tools/background.py` 的 `background_bash`（`schedules_task=True`）经接口层注入的
  `core.agent.DeferredTaskPort.schedule(...)` 落库为 `background_tasks` 的 queued 任务
  与 `task_continuations` 的 pending 项，并立即 yield `TaskSubmitted` + 回执
  `ToolResponse`，原回合照常结束（提交即回执）。
- 独立进程 `mini-agent-worker`（`interfaces/worker.py` 的 `BackgroundTaskWorker`）从
  SQLite 租约队列领取：`claim_background_task`（`attempt+1`、`worker_id`、`lease_until`）、
  心跳续租；租约过期的由 `requeue_expired_background_tasks` 重新入队（超过上限判 failed）。
  执行 cwd 为会话所属工作区 root，与 `bash` 共用 `pre_bash` / `post_bash` 钩子与
  `shell_environment_policy`；全量输出落 `~/.mini-agent/tasks/<task_id>.log`，
  只有截断的 `output_preview` 会进上下文。
- 任务终态后，web 进程的续跑线程（`interfaces/web/tasks.py` 的 `start_continuation_loop`、
  `SessionManager.process_task_continuations`）拿 `session.lock`：`kind=notify` 追加
  `NotificationMessage` 并 `Agent.notify(text)` 起新回合；`kind=resume`（挂起型变体
  `background_bash_wait`）用同一 `tool_call_id` 的 `ToolResponse` 调 `Agent.resume(...)`。
  启动时 `reset_resumed_continuations` 做对账。
- 不变量：每 session 一把 `session.lock`；`manager.save` 是整份 history 覆盖写、只在
  回合边界落盘；会话缓存进程内、uvicorn 单 worker，所以续跑只能在 web 进程；`core`
  不做 I/O，调度只走端口；读接口走快照不加锁；at-least-once（可重跑，任务需幂等）。
- 设计取舍：本地 worker 进程 + SQLite 租约队列（不引入 Redis / Celery）；通知型为主、
  挂起型为可选变体；放弃进程内线程、脱离子进程等备选。

## 扩展点

### 新增模型 provider

1. 在 `providers/` 下实现 `core.model.ChatModel`；需要流式输出时再实现 `stream`。
2. 在 `bootstrap.build_agent()` 中根据 `settings.model` 选择实现。
3. 核心与接口层不需要改动。

### 新增历史存储

在 `storage/` 下实现 `core.history.HistoryStore` 的 `load` / `save`（覆盖语义），
由接口层或组合根注入。

### 新增工具

按 [tools/AGENTS.md](tools/AGENTS.md) 的契约实现 `Tool`，并在
`tools/__init__.py` 的 `default_registry()` 中注册。

### 新增接口

在 `interfaces/` 下新建入口，调用 `bootstrap.build_agent()`；历史持久化在 `run`
之外通过 `HistoryStore` 完成，不要修改 `core/`。

## 测试与风格

```bash
uv sync --extra dev --extra web
uv run pytest -v
```

- 测试用假模型，不联网；Web 用例在缺少 `web` extra 时自动跳过。
- `ruff` 行宽 88，`target-version = py313`。
- 使用 `from __future__ import annotations` 与完整类型注解。
- `core/` 与其余非接口代码禁止 `print` / `input`。
