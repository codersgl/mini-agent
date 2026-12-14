/* 从后端历史恢复对话（工具调用按 tool_call_id 与结果配对）。 */

import { scrollToBottom } from "../ui/scroll.js";
import { fromServerList } from "../core/attachments.js";
import {
  appendAssistantNotice,
  appendAssistantStatic,
  appendContextMarker,
  appendToolCard,
  appendUserMessage,
  clearMessages,
  refreshTurnActions,
  resolveTarget,
  showWelcome,
} from "./messages.js";
import { createToolCard, settleToolCard, updateToolCard } from "./tools.js";

export function renderHistory(messages, container) {
  clearMessages({ container });
  const visible = Array.isArray(messages)
    ? messages.filter((message) => message.type !== "system")
    : [];

  if (visible.length === 0) {
    showWelcome(container);
    return;
  }

  const toolResults = new Map();
  for (const message of messages) {
    if (message.type === "tool" && message.tool_call_id) {
      toolResults.set(message.tool_call_id, message.content || "");
    }
  }

  // 先把所有消息构建到离屏 DocumentFragment，最后一次性挂载：
  // 避免逐条向已挂载的容器 append 造成 N 次同步重排（打开长会话卡顿的主因之一）。
  const fragment = document.createDocumentFragment();

  for (const message of messages) {
    if (message.type === "summary") {
      appendContextMarker(undefined, fragment);
      continue;
    }

    if (message.type === "notification") {
      appendAssistantNotice(message.content || "", fragment);
      continue;
    }

    if (message.type === "user") {
      appendUserMessage(
        message.content || "",
        fragment,
        fromServerList(message.attachments),
      );
      continue;
    }

    if (message.type === "assistant") {
      if (message.content || message.reasoning_content) {
        appendAssistantStatic(
          message.content || "",
          message.reasoning_content || "",
          fragment,
        );
      }
      for (const call of message.tool_calls || []) {
        const hasResult = toolResults.has(call.id);
        const card = createToolCard(call);
        if (hasResult) {
          updateToolCard(card, toolResults.get(call.id));
        } else {
          settleToolCard(card, "未完成");
        }
        appendToolCard(card, fragment);
      }
    }
  }

  resolveTarget(container).append(fragment);
  refreshTurnActions(container);
  scrollToBottom();
}
