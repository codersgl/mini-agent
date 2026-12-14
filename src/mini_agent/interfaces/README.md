# interfaces 接口层

入口适配层，只负责 I/O 与协议转换，不含领域逻辑。

| 路径 | 职责 |
| --- | --- |
| `cli.py` | `mini-agent` 命令：单轮提问或 REPL，支持 `/compact`、`/context`、`/thinking`、`/reset`、`/help` |
| `web/` | FastAPI + SSE 后端与内置前端，见 [web/README](web/README.md) |
| `worker.py` | `mini-agent-worker` 后台任务执行进程：`BackgroundTaskWorker` 领取 SQLite 租约队列任务并执行 |

后台任务（`background_bash`）由 `worker.py` 的 `mini-agent-worker` 执行，`web/` 侧负责
调度、续跑与通知；跨层说明见 [`../README.md`](../README.md) 的「后台任务（跨层）」。

约定：

- 通过 `bootstrap.build_agent()` 构造 `Agent`。
- 历史持久化在 `run` 之外用 `HistoryStore` 等存储端口完成。
- Web 的 `SessionManager` 是薄 façade，内部拆成 `SessionRegistry` / `WorkspaceService` /
  `TitleService` / `ContinuationRunner` 四个服务。
- 只在接口层使用 `print` / `input` / HTTP 等 I/O。
- 新增入口不要修改 `core/`；桌面壳放在仓库根目录 `desktop/`，复用同一后端。
