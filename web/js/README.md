# js 前端逻辑

原生 ES Module，无构建步骤。`main.js` 是入口，只负责组装与启动；其余代码分
`core/`、`chat/`、`ui/` 三层。返回 [web 概览](../README.md)。

## 分层与依赖

- `core/`：与业务无关的基础设施（fetch、鉴权、状态、存储、工具函数等），不反向
  依赖上层。
- `chat/`：对话业务（会话、流式、消息、Markdown、工具卡片），可依赖 `core/` 与 `ui/`。
- `ui/`：通用界面交互（输入框、状态、侧栏、斜杠菜单等），依赖 `core/`。

依赖方向：`ui/*` 与 `chat/*` → `core/*`，`chat/*` → `ui/*`；`core/*` 不再上依赖，
`main.js` 只做组装与启动。逐文件说明见 [core/README](core/README.md)、
[chat/README](chat/README.md)、[ui/README](ui/README.md)。

## 行为要点

- 首次加载创建会话，把 `session_id` 存入 `localStorage`；刷新后从
  `GET /sessions/{id}/messages` 恢复历史。
- 发送消息走流式端点，增量文本、思考过程、工具调用和工具输出实时渲染。
- 图片附件入口：输入框粘贴、回形针按钮（`#attachImage`/`#imageInput`）选文件、
  拖拽文件到页面；三路都走 `attachments.addFiles()` 本地压缩并显示缩略图。
- 用户 / 助手消息在 hover 或聚焦时显示操作条「复制」（原始 Markdown 文本）；
  最后一条助手回答还可「重新生成」，最后一条用户消息可「编辑后重发」——
  两者都调用 `POST /sessions/{id}/regenerate[/stream]` 回退该回合后重跑
  （`messages.js` 的 `refreshTurnActions` / `stream.js`）。
- 后台任务：`task_submitted` / `task_suspended` 事件触发 `pollTaskContinuation`
  轮询 `GET /sessions/{id}/status`，`pending_continuation` 变 false 后重载该会话
  消息（`session.js`）；`task_suspended` 还会显示「已提交后台任务」提示。
- 流式渲染对高频 delta 做节流（约 80ms 合并一次，长文本自适应拉长间隔），并在
  **流式阶段跳过 highlight.js 代码高亮与 KaTeX 公式排版**（只做轻量转义/结构），
  在段落/工具调用边界和回合结束时再做一次完整的最终渲染，避免每个增量都整段重排
  Markdown、重跑高亮与公式（这是长回答/含代码回答卡顿的主要来源）。
- 滚动跟随用 `requestAnimationFrame` 合并、每帧最多滚一次，且“是否贴底”由滚动
  事件维护，不在每个增量上读取 `scrollHeight`，避免强制同步布局（layout thrash）。
- 生成过程中发送按钮会切换为「停止」按钮，通过 `AbortController` 中断请求并
  保留已生成的部分内容。
- 生成过程中按回车会把消息排队（显示在输入框上方，可取消），本轮正常结束后
  自动发送（不清掉等待期间输入的草稿）；被停止或出错时不自动发送，而是把
  消息放回输入框。连续排队会合并成一条。
- 支持**跨会话并行**：多个会话可以同时各自生成，互不阻塞。生成过程中可点击侧栏
  切换到其它会话：后台生成不中断、结果写回它自己的容器，切回即可看到完整内容。
  查看某个生成中的会话时，输入框可继续输入（回车排队下一条）并显示「停止」按钮；
  查看非生成中的会话时，可直接发送开启一条新的并行生成。侧栏会给每个正在生成
  的会话标题加一个脉冲小圆点。
- 向上滚动离开底部后出现「跳到最新」按钮；追加内容时只在原本贴底的情况下
  自动跟随。
- 流式期间暂停 `aria-live` 播报，结束后通过隐藏的 live region 一次性补发最终
  内容，避免屏幕阅读器被高频增量刷屏。
- 思考过程来自 `reasoning` 事件，显示在可折叠面板中；在首个答案片段到达后
  自动收起，并标注耗时。
- 工具调用以时间线展示：轨道对齐助手头像，节点表示运行中 / 完成 / 失败 /
  已中断；折叠时摘要行写明工具与关键参数（失败时附带原因），展开后是键值
  形式的参数与输出（含行数/大小，可复制）；运行中实时计时，长输出默认折叠。
  流结束或被中断时仍在运行的工具会收尾为「已中断」；历史里带后端中断占位
  结果（`core/agent.py` 的 `INTERRUPTED_TOOL_RESULT`）的工具同样按「已中断」
  渲染。
- 顶栏标题与页面标题优先使用服务端生成的会话标题（首个回合后由模型根据首条
  消息生成），尚无标题时退回首条用户消息，没有任何消息时显示「新对话」。标题改为
  **后台生成**（流在 `done` 就关闭）：前端收到 `done.title_pending` 后做一次有界轮询
  （`GET /sessions/{id}`）取回标题，拿到后更新顶栏并刷新侧栏；失败/超时则放弃。
- 侧栏列出历史会话（`GET /sessions`），顶部搜索框按标题 / 会话 ID 本地过滤
  （`core/sessionSearch.js`），显示各自标题并高亮当前会话，点击可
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
- 输入 `@` 弹出**文件提及**菜单：按光标处的查询（`@` 后的文字）搜索当前会话
  工作区里的文件（`GET /sessions/{id}/files?q=`），方向键选择、Enter/Tab 回填
  `@相对路径` 后继续输入；Esc 关闭，含空白的路径会用引号包起来。
- 支持新对话（`Ctrl/⌘ K`）、复制会话 ID、亮/暗主题切换；重置上下文通过
  `/reset` 斜杠命令完成。
- 侧栏页脚的「设置」按钮在主内容区打开一个非模态设置页（带返回按钮，Esc 可返回，
  侧栏仍可用；切换/新建会话会自动返回对话）：可切换「模型」（选择 provider 与填写
  模型名，`PATCH /sessions/{id}/settings` 生效并记入 `localStorage`）、切换「外观
  主题」（亮色 / 暗色 / 跟随系统，跟随系统时随系统深浅色实时切换）、调整「思考强度」
  （与输入区下拉同一份状态）、选择「发送方式」（Enter 或 ⌘/Ctrl+Enter 提交）并查看
  当前模型的「上下文窗口」上限（来自 `GET /sessions/{id}/settings`）。
- 历史中的工具调用按 `tool_call_id` 与结果配对后重新渲染。
- 欢迎页的示例提示词来自 `core/config.js` 的 `QUICK_PROMPTS`，点击后填入输入框；
  空会话时欢迎语与输入框合成一组、垂直居中（纯 CSS，见 `css/chat.css`）。
- 顶栏右侧显示当前会话的工作目录（`session.js` 的 `renderWorkspacePath`），路径过长
  时只留末尾两段（`core/utils.js` 的 `shortenPath`）。

Markdown 渲染与 XSS 安全见 [chat/README](chat/README.md)。
