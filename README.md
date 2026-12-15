# mini-agent

一个最小可用的工具调用 Agent：核心循环与 UI 解耦，CLI / Web 只做适配。

## 特性

- 纯领域核心：`core/` 不依赖第三方 SDK、不做 I/O，便于测试与复用。
- 可插拔模型：内置 OpenAI 兼容适配器，可替换为其他 provider。
- 内置文件、搜索与 Shell 工具，支持自行扩展。
- 会话历史可持久化到 SQLite，支持跨进程与刷新恢复。
- 会话自动命名：首个回合后由模型生成简短标题并持久化，侧栏按最近更新列出
  历史会话、可点击切换，标题也可手动修改或重新生成。
- 侧栏历史会话支持「⋯」操作菜单：重命名、重新生成标题与删除（删除当前会话会
  自动新建空会话）。
- 零构建 Web 前端，支持流式输出、Markdown 渲染、代码语法高亮、KaTeX 数学公式、
  思考过程与工具调用时间线，可随时停止生成；支持复制消息、重新生成最后一条回答
  与编辑最后一条用户消息后重发。
- 支持**跨会话并行生成**：多个会话可同时各自生成、互不阻塞；切换会话不会中断
  后台生成，切回即可看到最新内容，且可在任一非生成中的会话里直接开启新的并行生成。
- 支持**后台任务（提交即回执 + 完成通知）**：长耗时 bash / 构建 / 测试 / 批量处理可用
  `background_bash` 提交（立即返回 task_id，不阻塞；完成时以系统通知起新回合自动续跑）；
  可同时提交多个、谁先完成谁先回。本地 worker 进程 + SQLite 租约队列
  （`mini-agent-worker`）；需"等结果再继续"时可用挂起型变体 `background_bash_wait`。
  详见下文「后台任务」。
- 支持按**工作区**管理会话：每个工作区对应一个项目目录，其下的会话共享该目录作为
  文件/Shell 工具的根目录；侧栏按工作区分组展示，新建对话落在当前工作区。新建工作区
  时内置**目录浏览器**可视化选择目录（无需手动输入绝对路径），也可直接输入路径跳转。
  工作区可用 `[workspace] allowed_roots` 限定可选范围（默认任意已存在目录）。
- 支持在输入框**粘贴、选择或拖拽图片**随消息发送（多模态）：发送前本地压缩并显示
  缩略图预览，图片随消息写入历史并在气泡中展示；需模型支持图片输入（OpenAI vision
  兼容格式）。
- 思考强度可切换（默认 / 关闭 / 低 / 中 / 高 / 最高），并按 provider 映射参数。
- 同一轮回复里的多个普通工具调用会**并发执行**（适配 DeepSeek-V4.1-Flash-1214 的
  并行工具调用），事件与历史仍按请求顺序落盘。
- 侧栏「设置」面板：模型（provider / model，可运行期切换）、外观主题
  （亮色 / 暗色 / 跟随系统）、思考强度、发送方式（Enter 或 ⌘/Ctrl+Enter 提交）
  与当前模型的上下文窗口集中配置。
- 运行期切换模型：在配置里声明且具备 API key 的 provider 之间切换，切换后按
  新模型重新解析上下文窗口；历史、工具与思考强度保持不变。
- 实时显示上下文窗口用量：优先采用模型返回的真实 token 数，缺失时退回近似估算；
  接近上限时提示，可一键压缩。
- 斜杠命令：`/compact` 压缩上下文、`/context` 查看用量、`/reset` 清空、`/help`。
- 输入框支持 `@` 文件提及：输入 `@` 唤起当前工作区的文件候选，按路径过滤，
  方向键选择后回填 `@路径`（`@` 前可接空白或中文，邮箱这类连写不算）。

## 安装与快速开始

需要 Python 3.13+。

本项目是一个标准的可安装包（PEP 517 / hatchling）。默认配置与 Zero-build Web 前端
都已随包分发，因此**无需克隆仓库**即可安装使用。

### 方式一：直接安装（推荐，不用克隆）

```bash
# 独立命令行工具：装进由 uv 管理的隔离环境
uv tool install "mini-agent-toolkit[web]"

# 或安装进已有虚拟环境
pip install "mini-agent-toolkit[web]"

# 尚未发布到 PyPI 时，可直接从 git 仓库安装
uv tool install "mini-agent-toolkit[web] @ git+https://example.com/your-org/mini-agent.git"
# 也可先构建本地 wheel 再安装：uv build && pip install "dist/mini_agent_toolkit-*.whl[web]"
```

安装后准备好密钥即可运行（默认配置会读取这些环境变量）：

```bash
export DEEPSEEK_API_KEY=sk-...      # 或 export OPENAI_API_KEY=sk-...
mini-agent "用 echo 重复：hello"     # 单轮提问
mini-agent                          # 交互模式；/help 查看命令，exit/quit 退出
mini-agent-web                      # Web 控制台：http://127.0.0.1:8000
```

安装包里自带默认配置（`mini_agent/default_config.toml`）与内置前端，所以无需先手动
创建 `config.toml` 或 `web/` 目录。需要自定义 provider / 模型 / 提示词时，只需在
当前目录放一个 `config.toml`（或 `config.local.toml`）覆盖，或用 `--config` /
`MINI_AGENT_CONFIG` 指定，详见下文「配置」。

### 方式二：从源码开发

```bash
git clone <repo> && cd mini-agent
uv sync --extra web --extra dev
cp .env.example .env                # 填入 DEEPSEEK_API_KEY 或 OPENAI_API_KEY
uv run mini-agent "用 echo 重复：hello"
uv run mini-agent-web               # http://127.0.0.1:8000
```

## 配置

默认先读当前目录 `config.toml`，再用可选的 `config.local.toml` 覆盖（后者已
gitignore，适合放本地模型与密钥）。`--config` 或 `MINI_AGENT_CONFIG` 会改为只读
指定文件；`.env` 在启动时加载。若当前目录这两份配置都不存在（例如刚 `pip install`
完、在空目录里运行），则回退到随包分发的默认配置
`mini_agent/default_config.toml`，其内容与仓库根的 `config.toml` 一致。

启动目录下的 `AGENTS.md`（若存在）**仅在该目录被信任时**作为项目级指令追加到基础
`system_prompt` 之后，用于给 Agent 提供项目约定。首次在有 `AGENTS.md` 的目录运行
会询问是否信任（记入 `~/.mini-agent/trust.json`）；也可用 `--trust-here` 显式信任。
非交互入口（如 `mini-agent-web`）对未信任目录默认**不加载**，避免被仓库内容注入。

启用工作区后，**每个工作区按其自身根目录分别加载 `AGENTS.md`**（同样仅限受信任目录）：
CLI 用 `--trust-here` 信任当前目录；`mini-agent-web` 可用 `--trust-workspace <DIR>`
（可重复）信任额外的工作区目录。自动创建的默认工作区以启动目录的名字命名。

- `[providers.*]`：`base_url`、`api_key_env`、`timeout`、`max_retries`。
- `[agent]`：`provider`、`model`、`system_prompt`（基础提示词；受信任目录的
  `AGENTS.md` 会追加在其后）。
  - `reasoning_effort`：思考强度，`none|minimal|low|medium|high|xhigh|max`；
    留空使用模型默认。DeepSeek 会自动映射 `thinking` 开关。
  - `context_window`：上下文窗口大小（tokens），用于用量显示与压缩提示。留空时
    会先向 provider 的 `/models` 探测该模型的真实窗口（网关支持时，如
    `deepseek-flash` / `deepseek-v4-pro` 为 `1048576`），探测不到再退回内置模型表
    或默认值；显式配置始终优先。
  - `deepseek-flash` 是 DeepSeek 的滚动别名：2026-12-14 起指向
    **DeepSeek-V4.1-Flash-1214**（1M 上下文、384K 最大输出、支持图片输入）。详见
    [`docs/models.md`](docs/models.md)。
  - `compact_keep_recent`：`/compact` 时保留的最近对话轮数。
  - `title_max_chars`：会话自动命名标题的最大字符数（默认 20）。
- `[shell_environment_policy]`：`bash` 子进程的环境变量策略。
  `inherit`（`all|core|none`）、`ignore_default_excludes`（设为 `false` 即丢弃
  `*KEY*`/`*SECRET*`/`*TOKEN*`）、`exclude`、`include_only`、`set`。默认不脱敏。
- `[hooks]`：**仅从用户级 `~/.mini-agent/config.toml` 读取**（绝不来自仓库）的生命
  周期钩子。支持 `pre_bash`（非零退出即拦截命令）与 `post_bash`（审计/通知）。
- `[workspace]`：`allowed_roots`（字符串数组）为允许创建为工作区的父目录白名单；留空
  表示不限制（任意已存在目录都可作为工作区，适合本地单人使用）。
- 主循环不设步数上限：模型不再请求工具时结束；CLI 用 `Ctrl+C`、Web 用停止按钮
  可随时中断，中断后的历史仍可继续使用。
- 环境变量覆盖：`MINI_AGENT_PROVIDER`、`MINI_AGENT_MODEL`、
  `MINI_AGENT_BASE_URL`、`MINI_AGENT_TIMEOUT`、`MINI_AGENT_MAX_RETRIES`、
  `MINI_AGENT_SYSTEM_PROMPT`、`MINI_AGENT_REASONING_EFFORT`、
  `MINI_AGENT_CONTEXT_WINDOW`、`MINI_AGENT_COMPACT_KEEP_RECENT`、
  `MINI_AGENT_TITLE_MAX_CHARS`、`MINI_AGENT_HOME`（用户级目录，默认 `~/.mini-agent`）。

## 内置工具

| 工具 | 说明 |
| --- | --- |
| `echo` | 回显文本 |
| `read_file` | 读取 UTF-8 文本，支持 `offset` / `limit` |
| `write_file` | 覆盖写入文件，自动创建父目录 |
| `edit_file` | 精确文本替换，`replace_all` 控制全部替换 |
| `list_dir` | 列出目录内容 |
| `glob` | 按 glob 查找文件，支持 `**` |
| `grep` | 按正则搜索文件内容，支持 `include` 过滤 |
| `design_metrics` | 静态分析 Python 代码的耦合 / 内聚信号：模块 fan-in / fan-out、import 环、类级 LCOM4 / CBO（只读、启发式） |
| `bash` | 执行 shell 命令，返回输出与退出码 |
| `background_bash` | 提交长耗时 shell 任务，立即返回 task_id；完成后以系统通知起新回合自动续跑 |
| `background_bash_wait` | 挂起型变体：提交后挂起本回合，完成后用同一 tool_call_id 的 ToolResponse 续跑 |
| `web_search` | 联网搜索网页（DeepSeek Search API），返回标题 / URL / 摘要，支持 `site:`、`lang:`、`after:` 等检索语法（需配置 DeepSeek key） |
| `fetch_url` | 抓取单个网页并以 Markdown 返回正文（DeepSeek Fetch API，需配置 DeepSeek key） |

文件类工具以进程当前目录为工作目录，并拒绝访问该目录之外的路径；`bash` 同样
在该目录执行，但拥有与 Agent 进程相同的权限，请谨慎使用。

## 后台任务

`background_bash` 采用**提交即回执 + 完成通知**：调用后立即返回 task_id，本回合照常
结束；任务到终态后，Web 进程把一条 `NotificationMessage`（`[系统通知]`）追加进历史
并以 `Agent.notify()` 起一个新回合，模型看到结果后继续。可一次提交多个，谁先完成
谁先回。`background_bash_wait` 保留挂起型语义：本回合挂起，完成后用同一
`tool_call_id` 的 `ToolResponse` 走 `Agent.resume()` 续跑。

- 任务状态存于会话库（默认 `~/.mini-agent/sessions.db`）的 `background_tasks` 表
  （`task_kind` 记 `notify` / `resume`）：`queued → running → succeeded | failed | cancelled`。
  终态任务由 `TurnScheduler` 物化成 `session_turns` 的对应 turn（`session_state`
  phase 为 idle / running / suspended），按会话串行、跨会话并行执行。
- 由独立进程 `mini-agent-worker`（`interfaces/worker.py` 的 `BackgroundTaskWorker`）
  从 SQLite 租约队列领取并执行：`worker_id` + `lease_until` 心跳续租（30s），租约
  过期且未超过重试上限的重新入队，超限判 `failed`；web 进程负责启动对账与续跑。
  工作目录等于会话所属工作区 root，权限、`pre_bash` / `post_bash` 钩子与
  `shell_environment_policy` 与 `bash` 一致。
- 全量输出写到 `~/.mini-agent/tasks/<task_id>.log`，注入上下文的只是截断的
  `output_preview`（并提示可用 `read_file` 看完整输出）；任务自带 `timeout`，超时判 `failed`。

## 接口

- **CLI**：`mini-agent`，单轮提问或交互模式；支持 `--reasoning-effort`、`--trust-here`
  与 `/compact`、`/context`、`/thinking <level>`、`/reset`、`/help`。
- **Web**：`mini-agent-web`，默认监听 `127.0.0.1`，提供 HTTP / SSE 接口，
  并托管内置聊天前端；启动打印带一次性 `?token=` 的访问地址，接口需
  `Authorization: Bearer`；会话库默认存于 `~/.mini-agent/sessions.db`（目录 0700、
  文件 0600，`--db` 可覆盖）。页面上可切换思考强度与外观主题、通过「设置」面板
  调整偏好、查看上下文用量并一键压缩。
- **Worker**：`mini-agent-worker`，后台任务执行进程；与 `mini-agent-web` 共用同一个
  `sessions.db`（默认 `~/.mini-agent/sessions.db`，`--db` 可覆盖）。

详细协议与会话约束见
[`src/mini_agent/interfaces/web/README.md`](src/mini_agent/interfaces/web/README.md)。

## 目录结构

```text
mini-agent/
├── src/mini_agent/     # Python 包：核心、适配器、工具与入口
├── web/                # 零构建静态前端（Node 仅用于测试与 lint）
├── desktop/            # 桌面壳预留
├── tests/              # 不依赖网络的单元测试
├── config.toml         # 默认配置（构建时会作为 default_config.toml 打进 wheel）
├── config.local.toml   # 可选本地覆盖（gitignore）
└── pyproject.toml
```

> 构建 wheel 时，`web/` 会被打进 `mini_agent/interfaces/web/static/`、`config.toml`
> 会被打进 `mini_agent/default_config.toml`（见 `pyproject.toml` 的
> `force-include`）。运行时由 `interfaces/web/app.py` 与 `core/config.py` 自动定位：
> 源码检出时用仓库根的 `web/` 与 `config.toml`，安装后则用包内的对应副本。

## 开发

```bash
uv sync --extra dev --extra web
uv run pytest -v          # 单元测试（含 test_architecture.py 的分层依赖约束）
uv run ruff check .       # 代码风格与常见缺陷检查
```

前端（可选）仍为零构建，Node.js 只用于开发期的测试与 lint：

```bash
cd web
npm install     # 安装 ESLint
npm test        # node:test，零依赖
npm run lint
```

## 打包与发布

```bash
uv build                    # 生成 sdist 与 wheel 到 dist/
uv publish                  # 发布到 PyPI（需先配置凭据）
```

wheel 自带前端与默认配置，发布后用户 `pip install mini-agent-toolkit[web]` 即可直接使用，
无需克隆仓库。可用下面的方式验证打包产物是否完整：

```bash
uv build
python -c "import zipfile,glob; z=zipfile.ZipFile(sorted(glob.glob('dist/*.whl'))[-1]); \
print(any('/static/index.html' in n for n in z.namelist()), \
      any(n.endswith('default_config.toml') for n in z.namelist()))"
```


## 安全

mini-agent 是一个**本地工具，以你的身份、你的权限运行，默认无沙箱**（`bash` 工具
可执行任意命令）。默认只监听 `127.0.0.1`，但在把它暴露到局域网/公网、或在不受信任
的仓库里运行之前，请先阅读 [安全模型](docs/security.md)；对不可信代码，请用
[容器](docs/container.md) 兜底。

`mini-agent-web` 启动时会在终端打印带一次性 `?token=` 的访问地址，请用**该地址**
打开控制台；接口要求 `Authorization: Bearer`，未带 token 的请求一律 `401`（详见
[安全模型 §2](docs/security.md)）。

## 更多文档

- [`docs/security.md`](docs/security.md)：安全模型与威胁边界
- [`docs/container.md`](docs/container.md)：在容器里运行 mini-agent
- [`docs/models.md`](docs/models.md)：DeepSeek 模型适配记录（DeepSeek-V4.1-Flash-1214）
- [`src/mini_agent/README.md`](src/mini_agent/README.md)：包结构、分层约定与扩展指南
- [`src/mini_agent/core/README.md`](src/mini_agent/core/README.md)：核心不变量、端口与事件模型
- [`src/mini_agent/interfaces/README.md`](src/mini_agent/interfaces/README.md)：接口层职责
- [`src/mini_agent/interfaces/web/README.md`](src/mini_agent/interfaces/web/README.md)：Web API、SSE 与会话模型
- [`src/mini_agent/tools/AGENTS.md`](src/mini_agent/tools/AGENTS.md)：新增工具规范
- [`web/README.md`](web/README.md)：零构建前端
