# Web 接口

FastAPI 适配层：HTTP / SSE → `SessionManager` → `Agent`。默认只监听 `127.0.0.1`。

## 文件

| 文件 | 职责 |
| --- | --- |
| `app.py` | `create_app()`：路由、SSE、静态前端挂载 |
| `schemas.py` | 请求/响应 Pydantic 模型与图片附件校验（从 `app.py` 拆出） |
| `sessions.py` | `SessionManager`：薄 façade（委托下面的服务） |
| `session_services.py` | `build_session_services()`：服务装配的组合根 + `SessionServices` 聚合 |
| `session_registry.py` | `SessionRegistry`：`session_id` → `Session`（`Agent` + 锁）的进程内缓存 |
| `workspace_service.py` | `WorkspaceService`：工作区 CRUD、根目录解析、目录浏览 |
| `title_service.py` | `TitleService`：与会话解耦的标题生成 |
| `turn_scheduler.py` | `TurnScheduler`：per-session mailbox + 显式状态机（见 `docs/scheduling-rfc.md`） |
| `tasks.py` | 后台任务：`SessionTaskPort`（调度端口）、`continuation_content`、`start_continuation_loop`（续跑轮询线程，走 `TurnScheduler`） |
| `__main__.py` | `mini-agent-web` 启动入口（含续跑线程的启动） |

## 启动

```bash
uv sync --extra web
uv run mini-agent-web --host 127.0.0.1 --port 8000 --db sessions.db
```

启动后访问 <http://127.0.0.1:8000>。

## 端点

| 方法与路径 | 说明 |
| --- | --- |
| `POST /sessions` | 创建会话，返回 `{session_id, workspace_id}`；可选 `?workspace_id=` 指定工作区（缺省归默认工作区，未知工作区 404） |
| `GET /sessions` | 按最近更新时间倒序列出所有会话 `{session_id, title, updated_at, workspace_id}` |
| `GET /sessions/{id}` | 读取会话信息 `{session_id, title, workspace_id}` |
| `GET /workspaces` | 列出工作区 `{id, name, root, created_at, updated_at}` |
| `POST /workspaces` | 新建工作区 `{name, root}`（目录须存在且为目录，如配置了 `allowed_roots` 还须在其下；否则 400） |
| `PATCH /workspaces/{id}` | 重命名工作区 `{name}` |
| `DELETE /workspaces/{id}` | 删除工作区并**级联删除其下所有会话**，返回 204；不存在返回 404 |
| `PUT /sessions/{id}/title` | 手动设置会话标题 `{title}`（空标题返回 400，会话不存在返回 404） |
| `POST /sessions/{id}/title` | 根据首条用户消息重新生成标题并返回 |
| `POST /sessions/{id}/messages` | 发送消息，返回回复、完整上下文、`usage` 与 `title` |
| `POST /sessions/{id}/messages/stream` | SSE 流式输出（回合结束后追加独立的 `title` 事件） |
| `POST /sessions/{id}/regenerate` | 重新生成最后一条回答（回退到最后一条用户消息后重跑）；可选 body `{message?, images?}`，带 `message` 即编辑后重发 |
| `POST /sessions/{id}/regenerate/stream` | 同上，SSE 流式版本（事件流与 `messages/stream` 相同） |
| `GET /sessions/{id}/messages` | 读取会话上下文（含 system / summary 消息） |
| `GET /sessions/{id}/context` | 上下文用量 `{tokens, limit, percent}`（优先模型返回的真实 token 数，缺失时估算） |
| `GET /sessions/{id}/settings` | 读取 `reasoning_effort`、`context_window`、当前 `model`/`provider` 与可切换的 `available_providers`（仅 name/base_url/has_key，不含密钥） |
| `PATCH /sessions/{id}/settings` | 更新 `reasoning_effort`（`null` 表示模型默认），或切换 `provider`/`model` |
| `POST /sessions/{id}/compact` | 压缩上下文，返回前后用量与最新消息 |
| `POST /sessions/{id}/reset` | 清空上下文（保留 system prompt），返回 204 |
| `DELETE /sessions/{id}` | 删除会话（历史与标题一并清除），返回 204；会话不存在返回 404 |
| `GET /sessions/{id}/tasks` | 列出该会话的后台任务（不含 `cwd` 等内部字段） |
| `GET /sessions/{id}/status` | `{"pending_continuation": bool}`：该会话是否有等待/续跑中的后台任务回合（前端轮询用） |
| `GET /tasks/{task_id}` | 读取单条后台任务，不存在 404 |
| `POST /tasks/{task_id}/cancel` | 取消 queued/running 任务，不存在或已终态 404 |
| `POST /sessions/{id}/tasks/continue` | 立即处理该会话已就绪的续跑项（正常由后台轮询线程自动做） |
| `GET /fs/directories` | 列出目录下的子目录，供「新建工作区」可视化选择（`path` 可选） |
| `GET /sessions/{id}/files` | 按 `q` 搜索会话工作区里的文件（`@` 文件提及用），返回 `{entries:[{path,name}], truncated}`；`path` 是相对工作区根目录的路径，`limit` 可选 |

> `/tasks/*` 与 `/fs/*` 与 `/sessions/*` 一样受 token + 同源校验保护。

`GET /sessions/{id}/files` 只在会话所属工作区根目录内遍历（跳过 `.git` / `node_modules`
/ `.venv` 等噪音目录），`q` 为空时按路径长度列出浅层文件；匹配按文件名前缀 >
文件名包含 > 路径包含 > 子序列排序。前端输入框输入 `@` 即调用该端点，选中后回填
`@相对路径`（含空格路径以引号包裹）。

## 工作区（会话分组 + 工具根目录）

- 一个**工作区** = 一个项目目录 + 一组会话。会话在创建时归属某个工作区（缺省为“默认
  工作区”，其根目录为服务启动目录），此后固定不变。
- 工作区的 `root` 会作为该工作区下所有会话的文件工具（`read_file` / `write_file` /
  `edit_file` / `list_dir` / `glob` / `grep`）与 `bash` 的工作目录；文件工具仍会拒绝
  访问 `root` 之外的路径。
- **注意**：`bash` 以 `root` 为 cwd，但拥有与进程相同的权限，可 `cd` 出去或访问绝对
  路径，因此“工作区”只是**工作目录约束**，不是沙箱隔离；需要隔离请用容器
  （见 `docs/container.md`）。
- 删除工作区会级联删除其下所有会话（前端有二次确认）。
- 会话切换模型（`PATCH /sessions/{id}/settings`）不影响其工作区与工具根目录。
- **按工作区分别加载 `AGENTS.md`**：会话构造 Agent 时会读取其工作区根目录下的
  `AGENTS.md` 追加到系统提示词——但**仅当该目录已被信任**（记于
  `~/.mini-agent/trust.json`）。默认工作区（启动目录）沿用 `--trust-here` / 原有信任表；
  其它工作区可用 `mini-agent-web --trust-workspace <DIR>`（可重复）在启动时信任，或事先
  在该目录运行一次 `mini-agent --trust-here`。未信任目录不加载，避免仓库内容注入。

## 发送消息的请求体

`POST /sessions/{id}/messages` 与 `.../messages/stream` 接受同一个 JSON 体：

```json
{
  "message": "帮我看看这张图",
  "images": [{ "media_type": "image/png", "data": "<base64>" }]
}
```

- `message` 可为空字符串，但 `message` 与 `images` 不能同时为空（否则 422）。
- `images[].data` 为 **base64 编码且不含 `data:` 前缀**；`media_type` 支持
  `image/png` / `image/jpeg` / `image/gif` / `image/webp`。
- 限制：最多 4 张、单张解码后不超过 3 MB、类型须在白名单内，越界返回 400；
  请求体整体上限 20 MB。若模型不支持图片输入，provider 会返回错误，按普通请求
  错误处理即可。
- 图片随用户消息写入历史（`UserMessage.attachments`），多模态适配器会把它转成
  OpenAI `image_url`（data URL）内容块下发给模型。Web 前端可在输入框粘贴图片、
  点回形针按钮选择文件或直接拖拽图片添加，发送前会在本地压缩并生成缩略图预览。

## 重新生成与编辑后重发

`POST /sessions/{id}/regenerate` 与 `.../regenerate/stream` 会回退到最后一条
用户消息（丢弃该消息及其后的回答与工具调用）后重跑：

- 无请求体（或 `{}`）→ 原样重跑最后一条用户消息（重新生成）。
- `{"message": "新的内容"}` → 先把最后一条用户消息改写为该内容再重跑（编辑后
  重发）；可再带 `images` 替换原消息的图片（省略则沿用原图片）。
- 没有用户消息可回退、或会话有进行中的后台任务时返回 400；重跑失败时恢复回退
  前的历史。SSE 事件类型与 `messages/stream` 相同。

## SSE 事件

每条事件的 `data` 是一个 JSON 对象：

| `type` | 字段 | 说明 |
| --- | --- | --- |
| `text` | `text` | 增量文本 |
| `reasoning` | `text` | 增量思考过程（provider 支持时） |
| `tool_call` | `id`、`tool_name`、`params` | 开始执行工具 |
| `tool_result` | `id`、`content` | 工具执行结果 |
| `task_submitted` | `task_id`、`tool_call_id`、`tool_name`、`params` | 已提交后台任务，立即回执；前端开始轮询 `/sessions/{id}/status` |
| `queued` | `queue_position` | 挂起期间的消息已排队，等续跑完成后自动发送 |
| `task_suspended` | `task_id`、`tool_call_id`、`tool_name`、`params` | 挂起型工具调用：本回合挂起，完成后自动续跑 |
| `done` | `message`、`usage`、`title_pending` | 本轮结束，`usage` 为上下文用量（优先真实 token 数）；`title_pending` 为真表示首回合结束后会**在后台生成标题**，客户端可稍后轮询 `GET /sessions/{id}` 取回 |
| `error` | `detail` | 开始推送后出错 |

> 标题不再作为 SSE 事件下发：`done` 之后流**立即关闭**，标题由后台线程生成并写入
> 会话标题列，客户端按 `title_pending` 决定是否轮询（见下文「会话模型」）。

`reasoning` 事件仅在 provider 返回 `reasoning_content`（如 DeepSeek）时出现；
它只用于前端展示，不写入 `AssistantMessage.content`。但带工具调用时，适配器会
把 `reasoning_content` 保存在消息上并回传给模型（DeepSeek 的要求）。

## 会话模型

- 每个 `session_id` 惰性创建一个 `Agent`（`SessionRegistry.get`），首次访问时从存储恢复历史。
- 同一会话的**写**请求（生成、`compact`、`reset`、改设置、删标题等）经
  `SessionManager.locked(session_id)` 拿 `session.lock` 串行化，避免历史交错；**读**接口
  （`GET /messages`、`/context`、`/settings`）不加该锁，而是基于 `agent.history` 的
  列表快照读取，因此生成进行中也能立即返回，不会被整整一轮生成阻塞。会话表缓存在
  进程内，因此保持 **单 worker**（`uvicorn` 默认值）。
- 每个成功回合后 `manager.save()` 覆盖写入 `SqliteHistoryStore`（默认
  `sessions.db`），并带 session 的 `revision` 做乐观并发 CAS（`VersionedHistoryStore.
  save_if_revision`）：revision 不匹配说明别的写者先改了，抛 `StaleSessionError`。
  落盘在会话锁内完成。
- 会话自动命名：首个回合结束时，若尚无标题，根据首条用户消息生成一个简短标题并
  落盘；标题存在于 `session_history.title` 列，独立于消息，覆盖写历史不会清掉。
  标题通过 `ChatResponse.title`（非流式）或 `GET /sessions/{id}` 读回，也可通过
  `PUT`/`POST /title` 手动设置或重新生成。生成失败不影响主流程。
  > 标题生成与会话解耦：核心是 `core.agent.generate_title(model, first_user_text,
  > max_chars)`——只消费**首条用户消息**与一个模型，不读 Agent、不占会话锁。Web 层用
  > 应用默认配置（`settings.model`）构造一个**独立、不带工具**的模型（不随某会话运行期
  > 切换模型而变）。
  > **流式端点**：`done` 之后流**立即关闭**（不再等待标题，输入区/后续消息不再为标题
  > 停留）；若 `done.title_pending` 为真，则由后台线程在**锁外**生成标题并写入
  > `session.title`，前端据此有界轮询 `GET /sessions/{id}` 取回（拿到后更新顶栏与侧栏）。
  > 非流式 `POST /messages` 仍在返回前用这条独立路径同步生成标题，会给**首个回合**额外
  > 增加一次模型往返；追求低延迟的客户端建议使用流式端点。
- `compact` 用同一模型生成较早轮次的摘要，把摘要存为 `summary` 消息并保留
  最近若干轮；前端 `/compact` 与“压缩”按钮共用该端点。
- `settings` 的思考强度是运行时状态，Web 前端用 `localStorage` 记住选择，
  会话切换后重新下发；API 调用方也可直接 `PATCH`。
- 模型可在运行期切换：`PATCH /settings` 传 `provider` 与 `model` 即用目标
  provider 重建模型适配器并原地替换（保留历史、工具与思考强度），上下文窗口按
  「显式配置 > provider 探测 > 内置表」重新解析。仅暴露配置里声明且具备 API key
  的 provider；切换未知名或缺 key 的 provider 返回 400。模型选择同样是运行时
  状态，Web 前端用 `localStorage` 记住并在会话切换后重新下发。
- `reset` 清空上下文但保留当前 system prompt。
- `DELETE /sessions/{id}` 删除会话的历史、标题与进程内缓存的 Agent；删除后再次
  访问同一 `session_id` 会按全新会话恢复。前端侧栏的「⋯」菜单提供重命名、重新
  生成标题与删除，删除的是当前会话时自动新建空会话。
- 端点是同步函数，由 Starlette 放入线程池执行，不会阻塞事件循环。
- 请求体只接受消息文本与（可选的）base64 图片；API key 只从服务端环境变量或配置读取。

## 后台任务（提交即回执 + 完成通知）

- `background_bash` 调用由 `SessionTaskPort.schedule` 落库（`background_tasks`，
  `task_kind` 记 `notify` / `resume`），立即回一条 `ToolResponse` 回执并下发
  `task_submitted` 事件；原回合照常结束，会话可继续发消息、可同时提交多条。
- 任务由独立进程 `mini-agent-worker` 从 SQLite 租约队列领取执行（`worker_id` +
  `lease_until` 30s 心跳；租约过期重跑，超上限判 failed）。任务状态：
  `queued|running|succeeded|failed|cancelled`。
- `mini-agent-web` 启动时 `start_continuation_loop` 起守护线程，轮询
  `TurnScheduler.run_once()`：`materialize_finished_tasks` 把终态 `background_tasks`
  物化成 `session_turns` 的 notify / resume turn，按 `session_state.phase` 的 eligibility
  取队首（idle 取 user/notify；suspended 只取匹配 `awaiting_tool_call_id` 的 resume）→
  claim（lease）→ 经 `SessionRegistry.locked` 拿锁 → 执行 → 单事务
  `commit_session_turn`（history revision CAS + turn done + 新 phase）。同会话
  仍有未应答的挂起型 tool_call 时，`kind=notify` 不会被放行（等该会话的 resume
  续跑收尾），`Agent.notify` 也会拒绝这种调用。
- `background_bash_wait` 为挂起型变体：`task_suspended` 事件后本回合结束；前端
  `pollTaskContinuation` 轮询 `GET /sessions/{id}/status` 的 `pending_continuation`，
  变为 false 后 `openSession` 重载。`task_submitted` 同样触发该轮询。
- **挂起期间同会话的新消息排队**：会话有未应答的 tool_call 时，`POST /sessions/{id}/messages`
  返回 `queued=true` / `queue_position`，`.../messages/stream` 下发一条 `queued` 事件；
  不直接追加 `UserMessage`（否则会插到未应答的 `AssistantMessage.tool_calls` 之后，形成
  非法消息序列、被 provider 400 拒绝）。消息直接进 `session_turns` 的 `user` turn
  （重启不丢），由 `TurnScheduler` 在该会话回到 idle 后按 seq 依次执行
  （`SessionManager.queue_message`）。
- 全量输出落 `~/.mini-agent/tasks/<task_id>.log`，`output_preview` 截断后进上下文。
  工作目录=会话工作区 root，权限、钩子、`shell_environment_policy` 与 `bash` 一致。
- 非流式 `POST /messages` 响应含 `suspended` / `task_id`；SSE 增 `task_submitted` /
  `task_suspended` 事件（字段见 `core/README.md`）。

## 前端

`create_app()` 默认通过 `default_static_dir()` 自动定位前端目录：优先使用随 wheel
打包到包内的 `static/`（`pip install` 后），其次回退到仓库根的 `web/`（源码检出）。
找到后把它挂到 `/`，与 API 共用端口；也可显式传入 `static_dir=` 覆盖，或传
`static_dir=None` 关闭挂载（仅提供 API）。`mini-agent-web --static-dir <dir>` 亦可
覆盖。前端为零构建原生 HTML/CSS/JS，见
[web/README](../../../../web/README.md)。

## 测试

`tests/test_web.py` 通过注入 `SessionManager` 与假模型工厂避免真实请求；缺少
`web` extra 时用 `importorskip` 自动跳过。`tests/test_web_services.py` 覆盖各服务的
组合与委托；`tests/test_architecture.py` 强制分层依赖方向。

## 安全

默认只监听回环地址。已内置一次性 token 鉴权（`security.py`）：`mini-agent-web`
启动时打印带 `?token=` 的访问地址，接口要求 `Authorization: Bearer`，并校验
`Host`（防 DNS rebinding）、改写请求的 `Origin` 与 `Content-Type`（防 CSRF），
限制请求体大小，附加 CSP 等安全响应头。若仍要暴露到局域网或公网，请进一步收紧
`default_registry()`（例如只保留 `echo` 与指定 root 的文件工具）；当前工具集包含
`bash`。完整威胁模型见仓库根 [`docs/security.md`](../../../../docs/security.md)。
