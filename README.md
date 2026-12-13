# mini-agent

一个最小可用的工具调用 Agent：核心循环与 UI 解耦，CLI / Web / Desktop 只做适配。

## 目录结构

```
mini-agent/
├── src/mini_agent/
│   ├── __init__.py         # 唯一公开门面（re-export 全部公开 API）
│   ├── bootstrap.py        # 组合根：配置 + 模型 + 工具 → Agent
│   ├── core/               # 纯领域：不依赖第三方 SDK，不做 I/O 展示
│   │   ├── agent.py        # Agent 主循环（无 I/O）
│   │   ├── model.py        # ChatModel / StreamingChatModel 协议 + 流事件
│   │   ├── messages.py     # 对话消息数据结构
│   │   ├── config.py       # 配置加载（无 UI 依赖）
│   │   ├── errors.py       # 可预期错误
│   │   ├── events.py       # 流式运行时事件（text / tool_call / done）
│   │   └── history.py      # HistoryStore 端口 + 内存实现
│   ├── providers/
│   │   └── openai.py       # OpenAI 兼容模型适配器（唯一 import openai 处）
│   ├── storage/
│   │   └── sqlite.py       # HistoryStore 的 SQLite 适配器
│   ├── tools/
│   │   ├── base.py         # Tool 协议、ToolRegistry
│   │   ├── builtin.py      # echo
│   │   ├── files.py        # read_file / write_file / edit_file / list_dir
│   │   ├── search.py       # glob / grep
│   │   ├── shell.py        # bash
│   │   └── paths.py        # 文件工具的路径解析与工作目录约束
│   └── interfaces/
│       ├── cli.py          # 命令行入口
│       └── web/            # FastAPI 适配层（本地 HTTP 接口）
│           ├── app.py      # 路由：会话 / 消息 / 重置
│           ├── sessions.py # SessionManager：会话 → Agent + 锁
│           └── __main__.py # mini-agent-web 启动入口
├── tests/                  # 不依赖网络的单元测试
├── config.toml             # 默认配置（提交入库）
├── config.local.toml       # 可选本地覆盖（已在 .gitignore 中）
└── pyproject.toml
```

核心约定：`core/` 不 import 第三方包，也不出现 `print`、`input` 或模块级
全局状态；外部依赖只通过 `providers/`（模型）、`storage/`（持久化）和
`interfaces/`（入口）进入。`bootstrap.py` 是唯一知道具体实现的组合根，
新增入口时在 `interfaces/` 下调用 `bootstrap.build_agent()` 即可。

## 快速开始

```bash
uv sync
cp .env.example .env        # 或直接设置 DEEPSEEK_API_KEY
uv run mini-agent "用 echo 重复：hello"
uv run mini-agent           # 交互模式，/reset 清空上下文
uv sync --extra web         # 首次使用 Web 接口时安装可选依赖
uv run mini-agent-web       # 本地 Web 接口，默认 127.0.0.1:8000
uv sync --extra dev --extra web   # 首次运行测试时安装 pytest / httpx
uv run pytest -v            # web 用例在未装 web extra 时会自动跳过
```

## 配置

默认先读当前目录的 `config.toml`，再用可选的 `config.local.toml` 逐层覆盖
（后者已 gitignore，适合放本地模型/密钥配置）。`--config` 或
`MINI_AGENT_CONFIG` 会改为只读指定文件，不再叠加本地覆盖。`.env` 会在 CLI
启动时加载。

- `[providers.*]`：`base_url`、`api_key_env`（默认 `OPENAI_API_KEY`）、
  `timeout`、`max_retries`；也可直接写 `api_key`。
- `[agent]`：`provider`、`model`、`max_step`、`system_prompt`。
- 环境变量覆盖：`MINI_AGENT_PROVIDER`、`MINI_AGENT_MODEL`、
  `MINI_AGENT_BASE_URL`、`MINI_AGENT_TIMEOUT`、`MINI_AGENT_MAX_RETRIES`、
  `MINI_AGENT_MAX_STEP`、`MINI_AGENT_SYSTEM_PROMPT`。

## 会话持久化

`Agent` 只持有内存中的历史，不直接做持久化 I/O。需要跨进程或跨端恢复会话时，
通过 `HistoryStore` 端口读写，由接口层在 `run` 之外调用：

```python
from mini_agent import InMemoryHistoryStore, SqliteHistoryStore, build_agent

store = SqliteHistoryStore("sessions.db")  # 或 InMemoryHistoryStore()
agent = build_agent(history=store.load("session-1"))
reply = agent.run("你好")
store.save("session-1", agent.history)
```

`HistoryStore` 是覆盖式端口：`SqliteHistoryStore` 每次写入会替换该会话的
全部历史；同一文件可跨进程复用。`Context.to_dict()` / `Context.from_dict()`
提供与框架无关的序列化，SQLite 适配器内部即按 JSON 落盘。恢复历史时以当前配置
的 system prompt 为准，旧的 system 消息会被丢弃；因此更换配置不会残留过期的
system 提示。

## 内置工具

| 工具 | 说明 |
| --- | --- |
| `echo` | 原样回显文本 |
| `read_file` | 读取文本文件，支持 `offset` / `limit` |
| `write_file` | 写入（覆盖）文件，自动创建父目录 |
| `edit_file` | 精确文本替换，`replace_all` 控制是否全部替换 |
| `list_dir` | 列出目录内容 |
| `glob` | 按 glob 模式查找文件（支持 `**`） |
| `grep` | 按正则搜索文件内容，支持 `include` 过滤 |
| `bash` | 执行 shell 命令，返回输出与退出码 |

文件类工具（`read_file` / `write_file` / `edit_file` / `list_dir` /
`glob` / `grep`）默认以进程当前目录为工作目录，并拒绝访问该目录之外的路径；
`bash` 在该目录下执行，但命令本身拥有与 Agent 进程相同的权限，请谨慎使用。

## 新增工具

```python
from dataclasses import dataclass

from mini_agent.tools import Tool, default_registry


@dataclass(kw_only=True)
class WeatherTool(Tool):
    name: str = "weather"
    description: str = "Query current weather"
    parameters: dict = {
        "type": "object",
        "properties": {"city": {"type": "string"}},
        "required": ["city"],
    }

    def __call__(self, params: dict) -> str:
        return f"{params['city']}: sunny"
```

然后在 `bootstrap.build_agent()` 中注册到 registry（可在 `tools/builtin.py`
或独立的工具模块中提供 `register_*` 函数）。

## Web 接口（可选）

`interfaces/web/` 是纯适配层：复用 `build_agent()` 与 `HistoryStore`，核心循环
没有改动。默认只监听 `127.0.0.1`，适合本地使用。

```bash
uv sync --extra web
uv run mini-agent-web --port 8000 --db sessions.db
```

| 方法与路径 | 说明 |
| --- | --- |
| `POST /sessions` | 创建会话，返回 `session_id`（首次发消息时才真正构造 Agent） |
| `POST /sessions/{id}/messages` | 发送一条消息，返回回复与完整上下文 |
| `POST /sessions/{id}/messages/stream` | SSE 流式输出，逐条推送事件 |
| `GET /sessions/{id}/messages` | 读取会话上下文（含 system 消息） |
| `POST /sessions/{id}/reset` | 清空上下文（保留 system prompt），返回 204 |

```bash
curl -s localhost:8000/sessions
# {"session_id":"..."}
curl -s localhost:8000/sessions/<id>/messages \
  -H 'Content-Type: application/json' \
  -d '{"message":"用 echo 重复：hello"}'

# 流式：每条 SSE 事件的 data 都是一个 JSON 对象
curl -N localhost:8000/sessions/<id>/messages/stream \
  -H 'Content-Type: application/json' \
  -d '{"message":"你好"}'
```

事件类型（定义在 `core/events.py`，`to_dict()` 可直接 JSON 化）：

| `type` | 字段 | 说明 |
| --- | --- | --- |
| `text` | `text` | 增量文本，拼接后即完整回复 |
| `tool_call` | `id`、`tool_name`、`params` | 开始执行工具 |
| `tool_result` | `id`、`content` | 工具执行结果 |
| `done` | `message` | 本轮结束，携带完整 assistant 消息 |
| `error` | `detail` | 已开始推送后出错时以事件形式返回 |

约定与限制：

- 每个 `session_id` 对应一个 `Agent` 实例；同一会话的请求用锁串行化，避免
  历史交错。会话表在进程内缓存，因此请保持 **单 worker**（`uvicorn` 默认值）。
- 历史通过 `SqliteHistoryStore` 落盘（默认 `sessions.db`，已 gitignore），
  `manager.save()` 在每个成功回合后覆盖写入。
- 请求体只接受消息文本；API key 仍从服务端环境变量或配置文件读取，
  不会通过 HTTP 传入。
- 工具集与 CLI 相同，包含 `bash`。只监听回环地址时风险可控；若要暴露到
  局域网或公网，请先收紧 registry（例如只保留 `echo` 与指定 root 的文件工具）
  并加上鉴权。
- 端点使用同步函数，由 Starlette 放入线程池执行，因此 `agent.run()` 与工具
  的阻塞调用不会卡住事件循环。
- 流式端点基于 `Agent.run_stream()`；模型实现 `stream()` 时按增量推送，否则
  退化为单次调用（整段文本作为一个 `text` 事件），事件序列保持一致。
  `Agent.run()` 的行为与返回值不变。

## 后续 Desktop

- **Desktop**：桌面壳（Tauri / Electron）放在仓库根目录 `desktop/`，通过 HTTP
  或 sidecar 调用同一套后端；前端资源可放 `web/`，`interfaces/web` 会在该
  目录存在时自动挂载为静态首页。
- 若各端共用请求模型，可增加 `src/mini_agent/schema.py` 作为协议层，
  但核心数据结构（`core/messages.py`）应保持框架无关。
