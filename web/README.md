# web 前端

零构建静态前端，由 `mini-agent-web` 挂载到 `/`，不依赖 Node.js 或打包工具。
脚本使用原生 ES Module（`<script type="module">`），通过相对路径彼此引用。

## 目录结构

```text
web/
├── index.html
├── package.json        # Node 仅用于测试与 lint，不参与运行时
├── eslint.config.js    # ESLint flat config
├── assets/
│   └── favicon.svg
├── tests/
│   ├── markdown.test.js # Markdown 渲染器单元测试（node:test）
│   └── utils.test.js    # 纯函数单元测试
├── css/
│   ├── base.css        # 设计变量、暗色主题、reset、整体网格
│   ├── sidebar.css     # 侧栏、会话卡片、快捷提示
│   ├── chat.css        # 聊天外壳：顶栏、消息滚动区
│   ├── messages.css    # 消息布局、头像、气泡
│   ├── markdown.css    # Markdown 排版、思考过程、代码块
│   ├── tools.css       # 工具调用时间线卡片
│   ├── welcome.css     # 欢迎页与示例卡片
│   ├── composer.css    # 输入框与发送/停止按钮
│   ├── overlays.css    # toast、遮罩、noscript
│   └── responsive.css  # 响应式、动效降级与 keyframes
└── js/
    ├── main.js         # 入口：初始化并启动会话恢复
    ├── core/           # 与业务无关的基础设施
    │   ├── api.js      # fetch 封装与错误提取
    │   ├── config.js   # 存储键、默认文案、快捷提示词、头像 SVG
    │   ├── dom.js      # 页面节点集中查询
    │   ├── state.js    # sessionId / streaming / AbortController 全局状态
    │   ├── storage.js  # localStorage 安全读写
    │   └── utils.js    # 时间、字节、JSON、HTML 转义
    ├── chat/           # 对话业务
    │   ├── history.js  # 历史消息恢复与工具结果配对
    │   ├── markdown.js # 轻量 Markdown 渲染器
    │   ├── messages.js # 消息 DOM 与流式增量更新
    │   ├── session.js  # 会话创建、恢复、重置
    │   ├── stream.js   # 发送消息、SSE 分发与中断
    │   └── tools.js    # 工具调用卡片
    └── ui/             # 通用界面交互
        ├── clipboard.js
        ├── composer.js
        ├── events.js
        ├── prompts.js
        ├── scroll.js
        ├── sidebar.js
        ├── status.js
        ├── theme.js
        └── toast.js
```

依赖方向：`ui/*` 与 `chat/*` 依赖 `core/*`，`chat/*` 可依赖 `ui/*`，但 `core/*`
不反向依赖上层；`main.js` 只负责组装与启动。

## 行为要点

- 首次加载创建会话，把 `session_id` 存入 `localStorage`；刷新后从
  `GET /sessions/{id}/messages` 恢复历史。
- 发送消息走流式端点，增量文本、思考过程、工具调用和工具输出实时渲染。
- 流式渲染对高频 delta 做节流（约 80ms 合并一次），结束后再做一次完整渲染，
  避免每个增量都整段重排 Markdown。
- 生成过程中发送按钮会切换为「停止」按钮，通过 `AbortController` 中断请求并
  保留已生成的部分内容。
- 流式期间暂停 `aria-live` 播报，结束后通过隐藏的 live region 一次性补发最终
  内容，避免屏幕阅读器被高频增量刷屏。
- 内置轻量 Markdown 渲染：标题、列表（含嵌套与任务列表）、表格、引用、
  分隔线、围栏代码块、行内代码、粗体/斜体/删除线与链接；代码块和工具输出
  均可一键复制。
- 思考过程来自 `reasoning` 事件，显示在可折叠面板中；在首个答案片段到达后
  自动收起，并标注耗时。
- 工具调用以可折叠时间线卡片展示：运行状态、耗时、参数、输出行数/大小、
  失败高亮与长输出折叠。
- 支持新对话、重置上下文、复制会话 ID、亮/暗主题切换。
- 历史中的工具调用按 `tool_call_id` 与结果配对后重新渲染。
- 侧栏快捷入口与欢迎页示例卡片共用 `core/config.js` 的 `QUICK_PROMPTS`，
  文案只需维护一处。

所有 Markdown 都先转义 HTML，再生成受控标签，避免把模型输出当作 HTML 执行。

## 测试与静态检查

前端仍是零构建，Node 只用于开发期的测试与 lint（需要 Node.js 20+）：

```bash
cd web
npm install          # 安装 ESLint
npm test             # node:test，零依赖
npm run lint         # ESLint flat config
```

修改后刷新页面即可生效。新增模块时使用相对路径 import，并保持 `index.html`
中 CSS 的加载顺序。后端接口见
[src/mini_agent/interfaces/web/README.md](../src/mini_agent/interfaces/web/README.md)。
