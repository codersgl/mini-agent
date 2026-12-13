# mini-agent

一个最小可用的工具调用 Agent：核心循环与 UI 解耦，CLI / Web / Desktop 只做适配。

## 目录结构

```
mini-agent/
├── src/mini_agent/
│   ├── agent.py            # Agent 主循环（无 I/O）
│   ├── model.py            # OpenAI 兼容模型客户端 + ChatModel 协议
│   ├── messages.py         # 对话消息数据结构
│   ├── config.py           # 配置加载（无 UI 依赖）
│   ├── errors.py           # 可预期错误
│   ├── history.py          # HistoryStore 端口 + 内存实现
│   ├── bootstrap.py        # 组合根：配置 + 模型 + 工具 → Agent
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
│       └── cli.py          # 命令行入口（当前唯一的 UI 适配层）
├── tests/                  # 不依赖网络的单元测试
├── config.toml             # 默认配置（提交入库）
├── config.local.toml       # 可选本地覆盖（已在 .gitignore 中）
└── pyproject.toml
```

核心约定：`src/mini_agent/` 内除 `interfaces/` 外不允许出现 `print`、`input`、
框架依赖或模块级全局状态；新增入口时只需要在 `interfaces/` 下组装
`bootstrap.build_agent()`。

## 快速开始

```bash
uv sync
cp .env.example .env        # 或直接设置 DEEPSEEK_API_KEY
uv run mini-agent "用 echo 重复：hello"
uv run mini-agent           # 交互模式，/reset 清空上下文
uv run python -m unittest discover -s tests -v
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

## 后续 Web / Desktop

- **Web**：新增 `src/mini_agent/interfaces/web/`（FastAPI 应用），复用
  `build_agent()`；每个会话持有一个 `Agent` 实例。流式输出可在 `Agent.run`
  旁增加事件生成器，接口层无需改动核心逻辑。
- **Desktop**：桌面壳（Tauri / Electron）放在仓库根目录 `desktop/`，通过 HTTP
  或 sidecar 调用同一套后端；前端资源可放 `web/`。
- 若三类端共用请求模型，可增加 `src/mini_agent/schema.py` 作为协议层，
  但核心数据结构（`messages.py`）应保持框架无关。
