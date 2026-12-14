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
├── vendor/             # 本地 vendor 的第三方渲染库（离线可用，不走 CDN）
│   ├── katex/          # KaTeX 0.16.11：数学公式（含字体与 LICENSE）
│   └── highlight/      # highlight.js 11.10.0：代码语法高亮（含 LICENSE）
├── tests/
│   ├── markdown.test.js  # Markdown 渲染器单元测试（node:test）
│   ├── slash.test.js     # 斜杠命令解析的单元测试
│   ├── tools.test.js     # 工具调用摘要的单元测试
│   ├── utils.test.js     # 纯函数单元测试
│   └── viewState.test.js # 切换会话时视图/输入区状态推导的单元测试
├── css/
│   ├── base.css        # 设计变量、暗色主题、reset、整体网格
│   ├── sidebar.css     # 侧栏、页脚状态与通用图标按钮
│   ├── chat.css        # 聊天外壳：顶栏、消息滚动区
│   ├── messages.css    # 消息布局、头像、气泡
│   ├── markdown.css    # Markdown 排版、思考过程、代码块、数学公式块
│   ├── highlight.css    # 代码语法高亮（highlight.js token 配色，随主题切换）
│   ├── tools.css       # 工具调用时间线
│   ├── welcome.css     # 欢迎页与示例卡片
│   ├── composer.css    # 输入框、上下文用量、思考强度、排队提示、发送/停止
│   ├── overlays.css    # toast、遮罩、noscript
│   └── responsive.css  # 响应式、动效降级与 keyframes
└── js/
    ├── main.js         # 入口：初始化并启动会话恢复
    ├── core/           # 与业务无关的基础设施
    │   ├── api.js      # fetch 封装与错误提取
    │   ├── auth.js     # 从启动地址自举一次性 token，附 Bearer 头
    │   ├── config.js   # 存储键、思考强度选项、欢迎页示例、头像 SVG
    │   ├── dom.js      # 页面节点集中查询
    │   ├── slash.js    # 斜杠命令定义与纯解析函数
    │   ├── state.js    # sessionId / streaming / streamSessionId / queued / AbortController
    │   ├── storage.js  # localStorage 安全读写
    │   ├── utils.js    # 时间、字节、token、JSON、HTML 转义、文本截断
    │   └── viewState.js# 生成中切换会话时的视图/输入区状态推导（纯函数）
    ├── chat/           # 对话业务
    │   ├── commands.js # 斜杠命令执行（压缩、用量、重置、帮助）
    │   ├── history.js  # 历史消息恢复与工具结果配对
    │   ├── markdown.js # 轻量 Markdown 渲染器
    │   ├── messages.js # 消息 DOM 与流式增量更新
    │   ├── session.js  # 会话创建、恢复、切换、重置与侧栏历史列表
    │   ├── stream.js   # 发送消息、SSE 分发与中断
    │   ├── tools.js    # 工具调用卡片
    │   └── views.js    # 每个会话各自的消息容器（切换会话只换容器、保留后台生成 DOM）
    └── ui/             # 通用界面交互
        ├── clipboard.js
        ├── composer.js
        ├── context.js  # 上下文用量进度条
        ├── events.js
        ├── queue.js    # 生成期间排队发送下一条消息
        ├── reasoning.js# 思考强度选择与下发
        ├── scroll.js
        ├── sidebar.js
        ├── slash.js    # 斜杠命令菜单与键盘选择
        ├── status.js
        ├── theme.js
        ├── title.js    # 对话标题（服务端标题，回退首条用户消息）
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
- 生成过程中按回车会把消息排队（显示在输入框上方，可取消），本轮正常结束后
  自动发送（不清掉等待期间输入的草稿）；被停止或出错时不自动发送，而是把
  消息放回输入框。连续排队会合并成一条。
- 生成过程中仍可点击侧栏切换到其它会话查看：后台生成不中断、结果写回它自己的
  容器，切回生成中的会话即可看到完整内容。查看其它会话时输入框为只读（暂不能
  发送，避免跨会话并行），切回生成中的会话后可停止或继续排队。侧栏会给正在
  生成的会话标题加一个脉冲小圆点。
- 向上滚动离开底部后出现「跳到最新」按钮；追加内容时只在原本贴底的情况下
  自动跟随。
- 流式期间暂停 `aria-live` 播报，结束后通过隐藏的 live region 一次性补发最终
  内容，避免屏幕阅读器被高频增量刷屏。
- 内置轻量 Markdown 渲染：标题、列表（含嵌套与任务列表）、表格、引用、
  分隔线、围栏代码块、行内代码、粗体/斜体/删除线与链接；代码块和工具输出
  均可一键复制；围栏代码块按语言做语法高亮（highlight.js），行内 `$...$` /
  `\(...\)` 与块级 `$$...$$` / `\[...\]` 数学公式用 KaTeX 渲染。
- 思考过程来自 `reasoning` 事件，显示在可折叠面板中；在首个答案片段到达后
  自动收起，并标注耗时。
- 工具调用以时间线展示：轨道对齐助手头像，节点表示运行中 / 完成 / 失败 /
  已中断；折叠时摘要行写明工具与关键参数（失败时附带原因），展开后是键值
  形式的参数与输出（含行数/大小，可复制）；运行中实时计时，长输出默认折叠。
  流结束或被中断时仍在运行的工具会收尾为「已中断」；历史里带后端中断占位
  结果（`core/agent.py` 的 `INTERRUPTED_TOOL_RESULT`）的工具同样按「已中断」
  渲染。
- 顶栏标题与页面标题优先使用服务端生成的会话标题（首个回合后由模型根据首条
  消息生成），尚无标题时退回首条用户消息，没有任何消息时显示「新对话」。
- 侧栏列出历史会话（`GET /sessions`），显示各自标题并高亮当前会话，点击可
  切换；新建会话或首个回合生成标题后自动刷新列表。每个会话行右侧有「⋯」操作
  菜单：重命名（`PUT /sessions/{id}/title`）、重新生成标题
  （`POST /sessions/{id}/title`）与删除（`DELETE /sessions/{id}`）；删除当前
  会话后自动新建一个空会话。
- 输入框上方（上下文用量右侧）可切换思考强度（默认 / 关闭 / 低 / 中 / 高 /
  最高），选择存入 `localStorage`，会话切换后通过
  `PATCH /sessions/{id}/settings` 重新下发。
- 输入框上方显示上下文用量进度条与 token 数：优先使用模型返回的真实 token 数，
  拿不到时退回估算（估算会带上工具 schema 开销）；`done` 事件会带回最新用量，
  超过 70% / 90% 时变色提醒，右侧「压缩」按钮调用上下文压缩。
- 输入 `/` 弹出斜杠命令菜单，可用方向键与回车选择；`/compact` 压缩上下文，
  `/context` 查看用量，`/reset` 清空，`/help` 查看帮助。压缩后的历史在恢复时
  显示为「此前对话已压缩为摘要」分隔线。
- 支持新对话（`Ctrl/⌘ K`）、复制会话 ID、亮/暗主题切换；重置上下文通过
  `/reset` 斜杠命令完成。
- 历史中的工具调用按 `tool_call_id` 与结果配对后重新渲染。
- 欢迎页示例卡片来自 `core/config.js` 的 `QUICK_PROMPTS`，点击后填入输入框。

所有 Markdown 都先转义 HTML，再生成受控标签，避免把模型输出当作 HTML 执行。
数学公式与代码高亮的产物分别由 KaTeX（`trust:false`）和 highlight.js 生成，
只插入到已转义文本之外，不会执行模型输出中的原始 HTML。

### 第三方渲染库（本地 vendor）

为了保持「零构建 + 本机离线运行」，KaTeX 与 highlight.js 直接 vendor 到
`web/vendor/`，随静态资源一起由 `mini-agent-web` 托管，不依赖 CDN：

- `vendor/katex/`：KaTeX 0.16.11（`katex.min.js`、`katex.min.css` 与 `fonts/` 的
  woff2 字体），许可证见 `vendor/katex/LICENSE`。
- `vendor/highlight/`：highlight.js 11.10.0 浏览器构建（`highlight.min.js`，含常用
  语言），许可证见 `vendor/highlight/LICENSE`。

二者以普通 `<script>` 在 ESM 入口前加载，向 `window.katex` / `window.hljs` 挂载；
`chat/markdown.js` 在渲染时读取这两个全局对象，库缺失（如单元测试环境）时自动
降级为纯文本。升级时替换对应文件即可，无需改渲染代码。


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
