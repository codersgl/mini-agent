# web 前端

零构建静态前端，由 `mini-agent-web` 挂载到 `/`，不依赖 Node.js 或打包工具。

| 文件 | 职责 |
| --- | --- |
| `index.html` | 聊天界面骨架 |
| `styles.css` | 亮/暗主题与响应式布局 |
| `app.js` | 会话恢复、SSE 解析、消息渲染 |
| `favicon.svg` | 图标 |

行为要点：

- 首次加载创建会话，把 `session_id` 存入 `localStorage`；刷新后从
  `GET /sessions/{id}/messages` 恢复历史。
- 发送消息走流式端点，增量文本、工具调用和工具输出实时渲染。
- 支持新对话、重置上下文、复制会话 ID、复制代码块、亮/暗主题切换。
- 历史中的工具调用按 `tool_call_id` 与结果配对后重新渲染。

修改后刷新页面即可生效。后端接口见
[src/mini_agent/interfaces/web/README.md](../src/mini_agent/interfaces/web/README.md)。
