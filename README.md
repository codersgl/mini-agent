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
│   ├── bootstrap.py        # 组合根：配置 + 模型 + 工具 → Agent
│   ├── tools/
│   │   ├── base.py         # Tool 协议、ToolRegistry
│   │   └── builtin.py      # 内置工具（echo）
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
