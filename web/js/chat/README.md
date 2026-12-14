# js/chat 对话业务

会话与消息的核心业务逻辑，依赖 `core/`，可依赖 `ui/`。返回 [js 概览](../README.md)。

| 文件 | 职责 |
| --- | --- |
| `commands.js` | 斜杠命令执行（压缩、用量、重置、帮助） |
| `history.js` | 历史消息恢复与工具结果配对 |
| `markdown.js` | 轻量 Markdown 渲染器 |
| `messages.js` | 消息 DOM、消息操作条（复制 / 重新生成 / 编辑）与流式增量更新 |
| `session.js` | 会话创建、恢复、切换、重置与侧栏历史列表 |
| `stream.js` | 发送消息、SSE 分发与中断 |
| `tools.js` | 工具调用卡片 |
| `views.js` | 每个会话各自的消息容器（切换会话只换容器、保留后台并行生成的 DOM；非生成中的旧视图按 LRU 上限回收） |

## Markdown 渲染

`markdown.js` 是一个轻量 Markdown 渲染器：标题、列表（含嵌套与任务列表）、表格、
引用、分隔线、围栏代码块、行内代码、粗体/斜体/删除线与链接；代码块和工具输出均
可一键复制；围栏代码块按语言做语法高亮（highlight.js），行内 `$...$` / `\(...\)`
与块级 `$$...$$` / `\[...\]` 数学公式用 KaTeX 渲染。这两个库的 vendor 方式见
[vendor/README](../../vendor/README.md)。

`renderMarkdown(text, { streaming })` 支持流式模式：`streaming: true` 时跳过
highlight.js 与 KaTeX（只做转义与结构），把开销大的整段高亮/公式排版推迟到流结束
时的最终渲染（`streaming: false`，默认），从而避免长回答/代码回答在流式期间卡顿。

## 安全（XSS）

所有 Markdown 都先转义 HTML，再生成受控标签，避免把模型输出当作 HTML 执行。
数学公式与代码高亮的产物分别由 KaTeX（`trust:false`）和 highlight.js 生成，
只插入到已转义文本之外，不会执行模型输出中的原始 HTML。
