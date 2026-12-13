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
- 零构建 Web 前端，支持流式输出、Markdown 渲染、思考过程与工具调用时间线，可随时停止生成。
- 思考强度可切换（默认 / 关闭 / 低 / 中 / 高 / 最高），并按 provider 映射参数。
- 实时显示上下文窗口用量：优先采用模型返回的真实 token 数，缺失时退回近似估算；
  接近上限时提示，可一键压缩。
- 斜杠命令：`/compact` 压缩上下文、`/context` 查看用量、`/reset` 清空、`/help`。

## 快速开始

需要 Python 3.13+ 与 [uv](https://docs.astral.sh/uv/)。

```bash
uv sync
cp .env.example .env        # 填入 DEEPSEEK_API_KEY 或 OPENAI_API_KEY
uv run mini-agent "用 echo 重复：hello"
uv run mini-agent           # 交互模式；/help 查看命令，exit/quit 退出
```

Web 控制台（可选依赖）：

```bash
uv sync --extra web
uv run mini-agent-web       # http://127.0.0.1:8000
```

## 配置

默认先读当前目录 `config.toml`，再用可选的 `config.local.toml` 覆盖（后者已
gitignore，适合放本地模型与密钥）。`--config` 或 `MINI_AGENT_CONFIG` 会改为只读
指定文件；`.env` 在启动时加载。

启动目录下的 `AGENTS.md`（若存在）会作为项目级指令追加到基础 `system_prompt`
之后，用于给 Agent 提供项目约定。

- `[providers.*]`：`base_url`、`api_key_env`、`timeout`、`max_retries`。
- `[agent]`：`provider`、`model`、`system_prompt`（基础提示词，会被启动目录的
  `AGENTS.md` 追加）。
  - `reasoning_effort`：思考强度，`none|minimal|low|medium|high|xhigh|max`；
    留空使用模型默认。DeepSeek 会自动映射 `thinking` 开关。
  - `context_window`：上下文窗口大小（tokens），用于用量显示与压缩提示。留空时
    会先向 provider 的 `/models` 探测该模型的真实窗口（网关支持时，如
    `deepseek-flash` / `deepseek-v4-pro` 为 `1048576`），探测不到再退回内置模型表
    或默认值；显式配置始终优先。
  - `compact_keep_recent`：`/compact` 时保留的最近对话轮数。
  - `title_max_chars`：会话自动命名标题的最大字符数（默认 20）。
- 主循环不设步数上限：模型不再请求工具时结束；CLI 用 `Ctrl+C`、Web 用停止按钮
  可随时中断，中断后的历史仍可继续使用。
- 环境变量覆盖：`MINI_AGENT_PROVIDER`、`MINI_AGENT_MODEL`、
  `MINI_AGENT_BASE_URL`、`MINI_AGENT_TIMEOUT`、`MINI_AGENT_MAX_RETRIES`、
  `MINI_AGENT_SYSTEM_PROMPT`、`MINI_AGENT_REASONING_EFFORT`、
  `MINI_AGENT_CONTEXT_WINDOW`、`MINI_AGENT_COMPACT_KEEP_RECENT`、
  `MINI_AGENT_TITLE_MAX_CHARS`。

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
| `bash` | 执行 shell 命令，返回输出与退出码 |

文件类工具以进程当前目录为工作目录，并拒绝访问该目录之外的路径；`bash` 同样
在该目录执行，但拥有与 Agent 进程相同的权限，请谨慎使用。

## 接口

- **CLI**：`mini-agent`，单轮提问或交互模式；支持 `--reasoning-effort` 与
  `/compact`、`/context`、`/thinking <level>`、`/reset`、`/help`。
- **Web**：`mini-agent-web`，默认监听 `127.0.0.1`，提供 HTTP / SSE 接口，
  并托管内置聊天前端；页面上可切换思考强度、查看上下文用量并一键压缩。

详细协议与会话约束见
[`src/mini_agent/interfaces/web/README.md`](src/mini_agent/interfaces/web/README.md)。

## 目录结构

```text
mini-agent/
├── src/mini_agent/     # Python 包：核心、适配器、工具与入口
├── web/                # 零构建静态前端（Node 仅用于测试与 lint）
├── desktop/            # 桌面壳预留
├── tests/              # 不依赖网络的单元测试
├── config.toml         # 默认配置
├── config.local.toml   # 可选本地覆盖（gitignore）
└── pyproject.toml
```

## 开发

```bash
uv sync --extra dev --extra web
uv run pytest -v
```

前端（可选）仍为零构建，Node.js 只用于开发期的测试与 lint：

```bash
cd web
npm install     # 安装 ESLint
npm test        # node:test，零依赖
npm run lint
```

## 更多文档

- [`src/mini_agent/README.md`](src/mini_agent/README.md)：包结构、分层约定与扩展指南
- [`src/mini_agent/core/README.md`](src/mini_agent/core/README.md)：核心不变量、端口与事件模型
- [`src/mini_agent/interfaces/README.md`](src/mini_agent/interfaces/README.md)：接口层职责
- [`src/mini_agent/interfaces/web/README.md`](src/mini_agent/interfaces/web/README.md)：Web API、SSE 与会话模型
- [`src/mini_agent/tools/AGENTS.md`](src/mini_agent/tools/AGENTS.md)：新增工具规范
- [`web/README.md`](web/README.md)：零构建前端
