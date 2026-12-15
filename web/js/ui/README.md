# js/ui 界面交互

通用界面交互，依赖 `core/`。会话与流式等业务逻辑在 [chat/](../chat/README.md)。
返回 [js 概览](../README.md)。

| 文件 | 职责 |
| --- | --- |
| `attachments.js` | 待发送图片：粘贴捕获、压缩、缩略图预览与清理 |
| `clipboard.js` | 剪贴板（优先 Clipboard API，回退 `execCommand`） |
| `composer.js` | 输入框尺寸、焦点、快捷提示词与会话草稿 |
| `context.js` | 上下文用量进度条 |
| `events.js` | DOM 事件绑定，转交对应模块 |
| `mention.js` | `@` 文件提及菜单：搜索工作区文件、键盘选择与回填路径 |
| `queue.js` | 生成期间排队发送下一条消息 |
| `reasoning.js` | 思考强度选择与下发 |
| `scroll.js` | 消息区滚动辅助（跳到最新） |
| `settings.js` | 设置页（主区非模态）：模型（provider/model）、外观主题、思考强度、发送方式与上下文窗口 |
| `sidebar.js` | 移动端侧栏开合 |
| `slash.js` | 斜杠命令菜单与键盘选择 |
| `status.js` | 连接状态与生成状态的界面反馈 |
| `theme.js` | 亮/暗主题切换与「跟随系统」 |
| `title.js` | 对话标题（服务端标题，回退首条用户消息） |
| `toast.js` | 轻量 toast 提示 |
