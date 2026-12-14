# 安全模型（Security Model）

mini-agent 是一个极简 agent harness：内置文件、搜索等工具，其中 `bash` 是唯一
能执行任意命令的入口，命令以你的身份运行、默认无沙箱。本文件描述它的威胁模型、
默认行为与应当采用的应对控制项。

mini-agent 是一个**本地工具，以你的身份、你的权限行动**。它没有沙箱、没有审批
弹窗：边界由你在它周围画出来，边界之内每一个决定都由模型做出。

这既是它强大的原因，也是你必须清楚的风险来源。下面逐条说明边界在哪、默认行为
是什么、以及对应的控制项。**每一条都标注了实现状态：`已具备`／`部分`／`待实现`**，
请以此为准，不要把"策略"误当成"已生效"。

---

## 实现状态总览

| # | 控制项 | 当前实现 | 状态 |
|---|---|---|---|
| 1 | 明确披露"无沙箱、以你身份运行" | 本文档 + README 一句提示 | ✅ 已具备（本次补齐） |
| 2 | Web 仅监听 `127.0.0.1` | `interfaces/web/__main__.py` 默认 `127.0.0.1` | ✅ 已具备（可被 `--host` 覆盖） |
| 3 | Web 一次性 token + Host/Origin/CSRF 校验 | `interfaces/web/security.py` 中间件；启动打印带 `?token=` 的地址 | ✅ 已具备 |
| 4 | 请求体大小上限 | `security.py` 的 `max_body`（默认 1 MB，按 `Content-Length`） | ✅ 已具备 |
| 4b | 速率限制 | `security.py` 固定窗口（默认 600 请求 / 60s / 客户端，可配 `rate_limit`） | ✅ 已具备 |
| 5 | `AGENTS.md` 仅在受信任目录加载 | `core/trust.py` + `load_agents_prompt(trusted=...)`；`--trust-here` | ✅ 已具备 |
| 6 | 环境变量脱敏（`shell_environment_policy`） | `tools/shellenv.py` + `BashTool`；`Settings.shell_env_policy` | ✅ 已具备 |
| 7 | 命令前钩子（`pre_bash`）可否决 | `tools/hooks.py`；用户级 `~/.mini-agent/config.toml` 的 `[hooks]` | ✅ 已具备 |
| 7b | 后台任务与 `bash` 同权限同钩子 | `interfaces/worker.py` 复用 `tools/shell.py` 的 `pre_bash` / `post_bash` 与 `shell_environment_policy` | ✅ 已具备 |
| 8 | 本地数据权限（目录 0700 / 文件 0600） | `mini-agent-web` 默认 `~/.mini-agent/sessions.db`，目录 0700 / 文件 0600（**会话仍明文**） | ✅ 已具备 |
| 9 | 文件工具拒绝工作目录外路径 | `tools/paths.py:resolve_path` 已拦截 `..`／绝对路径／`~`／符号链接逃逸 | ✅ 已具备 |
| 10 | 不可信代码用容器/VM 兜底 | 无容器说明 | ✅ 已补齐（见 `container.md`） |
| 11 | 无遥测、外部请求可枚举 | 仅访问你配置的 provider（含 `/models` 探测） | ✅ 已具备 |

> ⚠️ 上表控制项已落地。**唯一无法靠"策略"消除的残余风险仍是 #10**：无沙箱下，被
> 提示词注入诱导的模型能做命令能做的一切。对外暴露或跑不受信任代码时，请叠加
> [容器](container.md) 与出网控制。

---

## 1. 命令以你的身份运行（Commands run as you）

`tools/shell.py` 的 `bash` 工具用 `subprocess.run(command, shell=True, cwd=<工作目录>)`
执行命令，**不降权、不沙箱、不设 allowlist**。因此模型运行的每条命令都能：

- 读写你的账号能访问的任意文件；
- 使用网络（`curl`／`pip`／`git push` 等）；
- 使用你的凭证（SSH key、git、云 CLI）；
- 读取继承来的全部环境变量（见第 5 条）。

在终端、Web、headless 任何入口都**不会先问你**。

**边界**：这是一条硬约束——想限制它，请在它**外面**加边界（容器/VM，见第 8 条
及 `container.md`），或实现第 7 条的 `pre_bash` 钩子做逐命令策略。

## 2. Web 界面仅本地 + token（The web interface is local）

`mini-agent-web` 默认监听 `127.0.0.1`（`interfaces/web/__main__.py`）。

> **实现（见 `interfaces/web/security.py`）**：启动时用
> `secrets.token_urlsafe(24)` 生成一次性 token，打印在访问地址里
> （`http://127.0.0.1:<port>/?token=...`）；受保护路径要求
> `Authorization: Bearer`（`hmac.compare_digest` 定长比较）；校验 `Host` 头必须是
> 本服务自身（防 DNS rebinding）；改写类请求额外校验 `Origin` 且强制
> `Content-Type: application/json`（挡跨站表单 CSRF，无 body 的 POST/DELETE 除外）；
> 附加 CSP（`default-src 'self'; frame-ancestors 'none'`）与 `nosniff`／
> `Referrer-Policy: no-referrer`；请求体按 `Content-Length` 限制在 1 MB。
> 前端从地址栏取 `?token=` 存入 `sessionStorage` 并抹掉地址栏参数，之后所有请求
> （含 SSE 的 `fetch`）都带 `Authorization`。静态资源本身不含敏感数据，可无 token
> 加载；一旦访问 `/sessions/*`、`/tasks/*` 或 `/fs/*` 则必须有 token。
>
> **边界**：token 只挡"未授权的人去驱动 Agent"，**挡不住被提示词注入诱导的模型本
> 身**（见第 10 条）。仍应保持 `127.0.0.1`，不要随意 `--host 0.0.0.0`。

## 3. 仓库内容是不可信输入（Repository content is untrusted input）

模型会读取你让它读的文件和命令输出；一个敌意的文件或网页可以**试图操纵它**
（提示词注入）。在没有沙箱的前提下，被操纵的模型能做命令能做的一切。

> **实现（见 `core/trust.py`）**：首次在带 `AGENTS.md` 的
> 目录启动时询问"是否信任此目录"；**只有受信任目录**才把 `AGENTS.md` 加载进首条
> 消息，未决定一律不加载。信任结果记在**用户私有** `~/.mini-agent/trust.json`（目录
> 0700 / 文件 0600），**不来自仓库**。CLI 交互式询问、`mini-agent --trust-here`
> 显式信任；`mini-agent-web` 为非交互入口，未信任目录默认不加载（加 `--trust-here`
> 可信任）。

## 4. 打开目录不执行目录里的东西（Opening a folder runs nothing from it）

> **目标**：读取目录（列目录、glob、grep）时**不执行**仓库 `.git/config` 里挂的
> 钩子或命令。
>
> **现状**：mini-agent 的 `list_dir`／`glob`／`grep` 只做文件系统读取，不执行仓库
> 内容，**符合**该原则。真正的执行入口只有 `bash`（见第 1 条）。

## 5. 你的环境会被继承（Your environment is passed on）

`bash` 启动的子进程**继承你的全部环境变量**，其中包含 `DEEPSEEK_API_KEY`／
`OPENAI_API_KEY` 等凭证。任何人都可以用 `env` 让模型把它们打印进对话与历史。

> **实现（见 `tools/shellenv.py`）**：在配置中支持
> ```toml
> [shell_environment_policy]
> inherit = "all"            # all | core | none
> ignore_default_excludes = false  # false 时丢弃 *KEY* / *SECRET* / *TOKEN*
> exclude = ["*_PASSWORD*"]
> # include_only = [...]
> # set = { ... }
> ```
> 开启后 `bash` 收到的子进程环境将剔除匹配的变量，避免模型在命令输出里意外看到
> 密钥。**注意：这不是安全边界**（命令仍能读文件、读 `~/.mini-agent/`），只是防止
> 密钥"顺手"进入上下文。
>
> **状态**：已实现。`Settings.shell_env_policy` 从 `[shell_environment_policy]` 解析，
> 由 `build_agent` 透传到 `BashTool`，命令子进程据此过滤环境。默认不脱敏（保持工作
> 流不变），设 `ignore_default_excludes = false` 即丢弃 `*KEY*/*SECRET*/*TOKEN*`。

## 6. 命令前钩子（pre_bash hooks）可否决命令

> **实现（见 `tools/hooks.py`）**：允许你在**用户级配置**
> （`$MINI_AGENT_HOME/config.toml`，默认 `~/.mini-agent/config.toml`，**绝不来自被
> 审计的仓库**）里挂生命周期钩子。目前支持 `pre_bash`（阻塞：收到一段含命令的 JSON
> 事件到 stdin，**非零退出即拦截该命令**，理由回传给模型）与 `post_bash`（观察：命令
> 执行后运行，不影响结果）。钩子可做审计日志、通知或策略检查，而不必改工具或提示词。
>
> **状态**：已实现。`[hooks]` 只从用户级 `~/.mini-agent/config.toml` 读取；
> `on_session_start` / `post_turn` 暂未实现。

## 7. 本地文件与会话数据（Local files）

> **实现**：`~/.mini-agent/` 目录 0700，会话库文件
> 0600。会话存放在私有目录下。
>
> **状态**：已实现。`mini-agent-web` 默认把会话库放到 `~/.mini-agent/sessions.db`，
> 目录 `0700`、文件 `0600`（`--db` 可覆盖路径）。**会话仍以明文 JSON 保存**（含工具
> 输出，可能含密钥），故"目录私有"是重要防线，不是加密。
>
> 另：`core/config.py` 允许在 `config.toml` 中**直接内联 `api_key`**，而
> `config.toml` 未被 `.gitignore`（仅 `config.local.toml` 被忽略）。请**始终用
> 环境变量**（`api_key_env`）提供密钥，把内联密钥只放在 `config.local.toml`。

## 8. 对不可信代码用容器/VM（For code you do not trust, use a container or VM）

mini-agent 没有沙箱。**在不受信任的仓库里，或希望无人值守运行时，请把边界放在
mini-agent 外面**——最简单的是一个只看得见你项目、且拥有独立 home 的容器。完整的
`Dockerfile` 与命令见 [`container.md`](container.md)。

## 9. 无遥测，外部请求可枚举（No telemetry）

mini-agent 不发送任何分析或使用统计。除你配置的模型服务（以及为探测上下文窗口而
调用的 `/models`）之外，没有其它外发请求。（前端为 KaTeX／highlight.js 的本地
vendor，不联网。）若未来引入 MCP 或联网检索，应同样在本文档逐条列出。

## 10. 提示词注入的边界（Prompt injection caveat）

即使实现了上面所有控制，**工具输出、文件内容、网页内容仍是不可信输入**，仍可能
诱导模型去执行命令。"目录信任 + 环境脱敏 + `pre_bash`"只能收窄和减缓，**不能消除**。
在没有沙箱的前提下，被操纵的模型能做命令能做的一切。要真正隔离，请叠加第 8 条的
容器/VM 以及出网控制。

## 11. 安全分类器拒答即终止（Safety refusals stop the turn）

> 若 provider 的安全分类器中止某次响应，则该响应不保留、不执行，也不换模型重试。
> 这是对 provider 行为的约定，具体取决于所用 provider。

## 12. 后台任务（background tasks）

`background_bash` / `background_bash_wait` 与 `bash` 同权限、无沙箱：工作目录是会话
所属工作区 root，并复用同一 `pre_bash` / `post_bash` 钩子（`tools/hooks.py`）与
`shell_environment_policy`（`tools/shellenv.py`）。任务由独立进程 `mini-agent-worker`
从同一 `sessions.db` 的 SQLite 租约队列领取并执行，全量输出写
`~/.mini-agent/tasks/<task_id>.log`（`output_preview` 截断后进上下文，仍是不可信输入）。
`/tasks/*` 端点（以及目录浏览 `/fs/*`）与 `/sessions/*` 一样受 token 鉴权。

---

## 配置示例（示意）

```toml
# ① 项目级：config.local.toml（本地覆盖，勿提交）—— 环境脱敏
[shell_environment_policy]
inherit = "core"
ignore_default_excludes = false      # 丢弃 *KEY* / *SECRET* / *TOKEN*
```

```toml
# ② 用户级：~/.mini-agent/config.toml（绝不来自仓库）—— 生命周期钩子
[hooks]
pre_bash = [{ command = "~/.mini-agent/hooks/check.sh", timeout_s = 10 }]
post_bash = ["~/.mini-agent/hooks/log.sh"]
```

目录信任写在用户私有 `~/.mini-agent/trust.json`，由 `--trust-here` 或启动时的交互
询问自动维护：

```json
{ "projects": { "/home/me/untrusted-repo": "untrusted" } }
```

## 报告漏洞

发现安全问题请通过项目 issue 私密反馈或维护者邮箱，勿公开披露细节；本策略的变更
会记录在 CHANGELOG。本项目的立场是：**如实说明边界，而不是假装有
沙箱。**
