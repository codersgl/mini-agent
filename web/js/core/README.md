# js/core 基础设施

与具体业务无关、可被 `chat/` 与 `ui/` 复用的底层模块，不反向依赖上层。
返回 [js 概览](../README.md)。

| 文件 | 职责 |
| --- | --- |
| `api.js` | fetch 封装与错误提取 |
| `attachments.js` | 图片附件纯工具：类型校验、data URL 与请求负载转换 |
| `auth.js` | 从启动地址自举一次性 token，附 `Authorization: Bearer` |
| `config.js` | 存储键、思考强度选项、欢迎页示例、头像 SVG |
| `dom.js` | 页面节点集中查询 |
| `mention.js` | `@` 文件提及的纯解析与回填函数 |
| `sessionSearch.js` | 侧栏会话搜索：标题 / 会话 ID 的大小写不敏感匹配（纯函数） |
| `slash.js` | 斜杠命令定义与纯解析函数 |
| `state.js` | `sessionId` / `streams`（按会话并行的多流）/ `queued` / `AbortController`，及 `isStreaming` 等辅助函数 |
| `storage.js` | `localStorage` 安全读写 |
| `utils.js` | 时间、字节、token、JSON、HTML 转义、文本截断 |
| `viewState.js` | 生成中（可多会话并行）时当前查看会话的视图/输入区状态推导（纯函数） |
