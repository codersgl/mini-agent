# 模型适配记录

## DeepSeek-V4.1-Flash-1214（2026-12-14）

DeepSeek 于 2026-12-14 将 V4.1 Flash 更新至 **DeepSeek-V4.1-Flash-1214**。官方更新日志要点：

- **API 模型名仍为 `deepseek-flash`**（滚动别名）：官方网页端、App 与 API 已同步切换，
  API 调用方式与价格均保持不变，无需改配置即可用上新模型。
- 上下文窗口 1,048,576 tokens（输入+输出）；单次响应输出上限 393,216 tokens。
- 输入模态：文本 + 图片。
- 思考强度：`low` / `high` / `max`（默认 `high`）。`none` 关闭思考；`minimal` 映射
  为 `low`，`medium` / `xhigh` 映射为 `high`（兼容旧取值）。
- 新版本重点提升长程 Agent 任务：**并行工具调用**（一轮回复里同时下发多个相互独立
  的 tool call，减少等待）与 **Computer Use**（自主操作电脑），以及从零构建项目的能力。

## mini-agent 的适配

| 项 | 状态 |
| --- | --- |
| 默认模型 | `config.toml` 的 `model = "deepseek-flash"` 即滚动别名，无需修改 |
| 无配置兜底 | `ModelConfig` / `load_settings` 的默认模型由已停用的 `deepseek-chat` 改为 `deepseek-flash` |
| 上下文窗口 | `MODEL_CONTEXT_WINDOWS["deepseek-flash"] = 1048576`；启动时优先用 `/models` 探测值 |
| 思考强度 | `reasoning_effort` 归一化覆盖 `none` / `low` / `high` / `max`，与官方档位一致 |
| 图片输入 | Web 输入框粘贴图片走 OpenAI 视觉（`image_url`）格式 |
| 并行工具调用 | 同一 assistant 消息里的多个普通 tool call 现在并发执行（`core/agent.py`） |
| 模型元数据 | `/models` 的 `context_window` / `max_output_tokens` / `input_modalities` / `effort` 均可解析（`providers/openai.py`） |

参考：

- [DeepSeek API 更新日志](https://api-docs.deepseek.com/zh-cn/updates/)
- [获取模型列表（`/models` 元数据）](https://api-docs.deepseek.com/zh-cn/api/list-models/)
- [Chat Completions API](https://api-docs.deepseek.com/zh-cn/api/create-chat-completion/)
