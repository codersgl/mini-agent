/* 发送消息、解析 SSE，并把事件分发到消息气泡与工具卡片。 */

import { readError } from "../core/api.js";
import { els } from "../core/dom.js";
import { state } from "../core/state.js";
import { autoResize } from "../ui/composer.js";
import { isNearBottom, scrollToBottom } from "../ui/scroll.js";
import {
  announce,
  markConnectionError,
  setStatus,
  setStreaming,
} from "../ui/status.js";
import {
  appendAssistantNotice,
  appendErrorBlock,
  appendReasoning,
  appendStoppedNote,
  appendText,
  appendUserMessage,
  beginAssistant,
  finalizeReasoning,
  flushAnswerRender,
  stopThinking,
} from "./messages.js";
import { createNewSession } from "./session.js";
import { createToolCard, updateToolCard } from "./tools.js";

/* 中断当前流式请求；未在生成时为无操作。 */
export function abortStreaming() {
  state.abortController?.abort();
}

export async function sendMessage(rawMessage) {
  const message = String(rawMessage ?? "").trim();
  if (!message || state.streaming) {
    return;
  }

  if (!state.sessionId) {
    try {
      await createNewSession({ greeting: false });
    } catch (error) {
      markConnectionError(error);
      appendErrorBlock(`无法创建会话：${error.message}`);
      return;
    }
  }

  els.messages.querySelector(".welcome")?.remove();
  appendUserMessage(message);
  scrollToBottom();
  els.input.value = "";
  autoResize();
  setStreaming(true);

  const ctx = {
    current: null,
    currentText: "",
    reasoningText: "",
    sawText: false,
    aborted: false,
    toolCards: new Map(),
    thinkingTimer: null,
    renderTimer: 0,
    reasoningTimer: 0,
    lastAnswerRender: 0,
    lastReasoningRender: 0,
    startedAt: 0,
    reasoningStartedAt: 0,
  };
  beginAssistant(ctx);

  const controller = new AbortController();
  state.abortController = controller;

  try {
    const response = await fetch(
      `/sessions/${encodeURIComponent(state.sessionId)}/messages/stream`,
      {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "text/event-stream",
        },
        body: JSON.stringify({ message }),
        signal: controller.signal,
      },
    );

    if (!response.ok) {
      throw new Error(await readError(response));
    }
    if (!response.body) {
      throw new Error("当前浏览器不支持流式响应");
    }

    setStatus("online", "本地接口在线");
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { done, value } = await reader.read();
      if (done) {
        break;
      }
      buffer += decoder.decode(value, { stream: true });
      buffer = drainSSE(buffer, ctx);
    }

    buffer += decoder.decode();
    if (buffer.trim()) {
      drainSSE(`${buffer}\n\n`, ctx);
    }
  } catch (error) {
    if (error?.name === "AbortError") {
      ctx.aborted = true;
      announce("已停止生成");
    } else {
      markConnectionError(error);
      const detail = error?.message || String(error);
      appendErrorBlock(detail);
      announce(`请求失败：${detail}`);
    }
  } finally {
    if (state.abortController === controller) {
      state.abortController = null;
    }
    stopThinking(ctx);
    finalizeReasoning(ctx);

    if (ctx.current) {
      flushAnswerRender(ctx);
      const hasOutput = Boolean(
        ctx.currentText.trim() || ctx.reasoningText.trim(),
      );
      if (hasOutput) {
        ctx.current.classList.remove("is-streaming");
        if (ctx.aborted) {
          appendStoppedNote(ctx);
        }
      } else {
        ctx.current.remove();
        ctx.current = null;
      }
    }

    if (ctx.aborted && !ctx.current && !ctx.sawText) {
      appendAssistantNotice("已停止生成");
    }

    setStreaming(false);
  }
}

/* 取渲染后的纯文本用于一次性播报，避免把 Markdown 标记和代码块按钮读出来。 */
function spokenAnswer(ctx) {
  const answer = ctx.current?.querySelector(".answer");
  if (!answer) {
    return ctx.currentText.trim();
  }
  const clone = answer.cloneNode(true);
  for (const node of clone.querySelectorAll(".code-head, .copy-button, .thinking")) {
    node.remove();
  }
  const parts = [];
  for (const child of clone.children) {
    const text = (child.textContent || "").replace(/\s+/g, " ").trim();
    if (text) {
      parts.push(text);
    }
  }
  const result = parts.length
    ? parts.join(" ")
    : (clone.textContent || "").replace(/\s+/g, " ").trim();
  return result.slice(0, 4000);
}

function drainSSE(buffer, ctx) {
  let boundary = buffer.indexOf("\n\n");
  while (boundary !== -1) {
    handleSSEBlock(buffer.slice(0, boundary), ctx);
    buffer = buffer.slice(boundary + 2);
    boundary = buffer.indexOf("\n\n");
  }
  return buffer;
}

function handleSSEBlock(block, ctx) {
  const data = block
    .split("\n")
    .filter((line) => line.startsWith("data:"))
    .map((line) => line.slice(5).trimStart())
    .join("\n");

  if (!data) {
    return;
  }

  let event;
  try {
    event = JSON.parse(data);
  } catch (error) {
    console.warn("无法解析 SSE 事件", data, error);
    return;
  }
  handleEvent(event, ctx);
}

function handleEvent(event, ctx) {
  switch (event.type) {
    case "text":
      if (event.text) {
        appendText(ctx, event.text);
      }
      break;

    case "reasoning":
      if (event.text) {
        appendReasoning(ctx, event.text);
      }
      break;

    case "tool_call": {
      const stick = isNearBottom();
      stopThinking(ctx);
      finalizeReasoning(ctx);
      if (ctx.current && !ctx.currentText.trim() && !ctx.reasoningText.trim()) {
        ctx.current.remove();
      }
      if (ctx.current) {
        ctx.current.classList.remove("is-streaming");
      }
      ctx.current = null;
      ctx.currentText = "";
      ctx.reasoningText = "";

      const card = createToolCard(event);
      card.dataset.started = String(performance.now());
      els.messages.append(card);
      ctx.toolCards.set(event.id, card);
      if (stick) {
        scrollToBottom();
      }
      break;
    }

    case "tool_result": {
      const stick = isNearBottom();
      finalizeReasoning(ctx);
      if (ctx.current && !ctx.currentText.trim() && !ctx.reasoningText.trim()) {
        ctx.current.remove();
        ctx.current = null;
        stopThinking(ctx);
      } else if (ctx.current) {
        ctx.current.classList.remove("is-streaming");
      }
      let card = ctx.toolCards.get(event.id);
      if (!card) {
        card = createToolCard({
          id: event.id,
          tool_name: "tool",
          params: {},
        });
        els.messages.append(card);
        ctx.toolCards.set(event.id, card);
      }
      updateToolCard(card, event.content || "");
      ctx.current = null;
      ctx.currentText = "";
      ctx.reasoningText = "";
      beginAssistant(ctx);
      if (stick) {
        scrollToBottom();
      }
      break;
    }

    case "done": {
      const finalMessage = event.message || {};
      stopThinking(ctx);
      finalizeReasoning(ctx);
      if (!ctx.sawText) {
        if (finalMessage.content) {
          appendText(ctx, finalMessage.content);
        } else if (!ctx.reasoningText.trim()) {
          appendAssistantNotice("模型没有返回内容。");
        }
      } else if (!ctx.currentText.trim() && finalMessage.content) {
        appendText(ctx, finalMessage.content);
      }

      if (ctx.current) {
        flushAnswerRender(ctx);
      }
      announce(spokenAnswer(ctx) || "回复已完成");

      if (ctx.current && !ctx.currentText.trim() && !ctx.reasoningText.trim()) {
        ctx.current.remove();
      }
      if (ctx.current) {
        ctx.current.classList.remove("is-streaming");
      }
      ctx.current = null;
      ctx.reasoningText = "";
      break;
    }

    case "error":
      stopThinking(ctx);
      finalizeReasoning(ctx);
      if (ctx.current) {
        if (ctx.currentText.trim() || ctx.reasoningText.trim()) {
          flushAnswerRender(ctx);
          ctx.current.classList.remove("is-streaming");
        } else {
          ctx.current.remove();
        }
      }
      ctx.current = null;
      ctx.reasoningText = "";
      appendErrorBlock(event.detail || "请求失败");
      announce(`请求失败：${event.detail || "未知错误"}`);
      break;

    default:
      console.debug("未知的 SSE 事件类型", event);
  }
}
