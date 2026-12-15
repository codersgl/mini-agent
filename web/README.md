# web 前端

零构建静态前端，由 `mini-agent-web` 挂载到 `/`，不依赖 Node.js 或打包工具。
脚本使用原生 ES Module（`<script type="module">`），通过相对路径彼此引用。

后端接口（HTTP / SSE / 会话模型）见
[src/mini_agent/interfaces/web/README.md](../src/mini_agent/interfaces/web/README.md)。

## 目录结构

```text
web/
├── README.md           # 本文件：概览与文档索引
├── index.html          # 单页入口：加载 CSS，按顺序引入 vendor 脚本与 ESM 入口
├── package.json        # Node 仅用于测试与 lint，不参与运行时
├── eslint.config.js    # ESLint flat config
├── assets/
│   ├── favicon.svg
│   └── fonts/          # 本地 vendor 的等宽字体，见下文「字体」
├── vendor/             # 本地 vendor 的第三方渲染库，见 [vendor/README](vendor/README.md)
├── tests/              # node:test 单元测试，见 [tests/README](tests/README.md)
├── css/                # 样式分层，见 [css/README](css/README.md)
└── js/                 # 前端逻辑，见 [js/README](js/README.md)
    ├── core/           # 与业务无关的基础设施，见 [core/README](js/core/README.md)
    ├── chat/           # 对话业务，见 [chat/README](js/chat/README.md)
    └── ui/             # 通用界面交互，见 [ui/README](js/ui/README.md)
```

## 分层与依赖

`ui/*` 与 `chat/*` 依赖 `core/*`，`chat/*` 可依赖 `ui/*`，但 `core/*` 不反向
依赖上层；`main.js` 只负责组装与启动。

## 文档索引

| 路径 | 职责 |
| --- | --- |
| [js/](js/README.md) | 入口、三层结构与整体行为要点 |
| [js/core/](js/core/README.md) | fetch / 鉴权 / 状态 / 存储 / 工具函数等基础设施 |
| [js/chat/](js/chat/README.md) | 会话、流式、消息渲染、Markdown 与 XSS 安全 |
| [js/ui/](js/ui/README.md) | 输入框、状态、侧栏、斜杠菜单等交互 |
| [css/](css/README.md) | 样式分层与加载顺序 |
| [tests/](tests/README.md) | 单元测试与 ESLint |
| [vendor/](vendor/README.md) | KaTeX / highlight.js 本地 vendor |

## 字体

界面文字用系统无衬线字体栈；工具名、命令、代码与数字统一用等宽字体 IBM Plex Mono
（`assets/fonts/`，latin 子集 400 / 500 / 600，woff2，共约 45KB）。取自
`@fontsource/ibm-plex-mono` 5.3.2，SIL Open Font License 1.1，许可证见
`assets/fonts/LICENSE`。与 vendor 目录一样本地托管、不依赖 CDN；中文与其余字符
回退到字体栈里的系统字体。
