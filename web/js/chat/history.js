/* 从后端历史恢复对话（工具调用按 tool_call_id 与结果配对）。 */

import { els } from "../core/dom.js";
import { scrollToBottom } from "../ui/scroll.js";
import {
  appendAssistantStatic,
  appendUserMessage,
  clearMessages,
  showWelcome,
} from "./messages.js";
import { createToolCard } from "./tools.js";

export function renderHistory(messages) {
  clearMessages();
  const visible = Array.isArray(messages)
    ? messages.filter((message) => message.type !== "system")
    : [];

  if (visible.length === 0) {
    showWelcome();
    return;
  }

  const toolResults = new Map();
  for (const message of messages) {
    if (message.type === "tool" && message.tool_call_id) {
      toolResults.set(message.tool_call_id, message.content || "");
    }
  }

  for (const message of messages) {
    if (message.type === "user") {
      appendUserMessage(message.content || "");
      continue;
    }

    if (message.type === "assistant") {
      if (message.content) {
        appendAssistantStatic(message.content);
      }
      for (const call of message.tool_calls || []) {
        const hasResult = toolResults.has(call.id);
        const card = createToolCard(
          call,
          hasResult ? toolResults.get(call.id) : undefined,
        );
        if (!hasResult) {
          card.classList.remove("is-running");
          card.classList.add("is-missing");
          card.querySelector(".tool-state").textContent = "未完成";
        }
        els.messages.append(card);
      }
    }
  }

  scrollToBottom();
}
