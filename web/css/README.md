# css 样式

按职责分层的原生 CSS，无构建。返回 [web 概览](../README.md)。

| 文件 | 职责 |
| --- | --- |
| `base.css` | 设计令牌（配色 / 字体 / 阴影）、明暗主题、reset、整体网格 |
| `sidebar.css` | 侧栏、页脚状态与通用图标按钮 |
| `chat.css` | 聊天外壳：顶栏、消息滚动区 |
| `messages.css` | 消息布局、头像、气泡与消息操作条 |
| `markdown.css` | Markdown 排版、思考过程、代码块、数学公式块 |
| `highlight.css` | 代码语法高亮（highlight.js token 配色，随主题切换） |
| `tools.css` | 工具调用时间线 |
| `welcome.css` | 欢迎页与示例提示词 |
| `composer.css` | 输入框、上下文用量、思考强度、排队提示、文件提及菜单、发送/停止 |
| `overlays.css` | toast、遮罩、noscript |
| `settings.css` | 设置页布局（主区非模态）、分段选择器与下拉 |
| `responsive.css` | 响应式、动效降级与 keyframes |

加载顺序由 `index.html` 决定：`base.css` 先加载以定义变量与 reset，其余按功能
叠加。新增样式表时保持这一顺序。
