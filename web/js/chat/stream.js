/* 发送消息、解析 SSE，并把事件分发到消息气泡与工具卡片。
 *
 * 生成与「正在查看哪个会话」解耦：流绑定到某个 sessionId（ctx.sessionId），
 * 渲染写入该会话自己的容器（ctx.view）。因此生成期间可以切到别的会话查看，
 * 后台流仍会继续把结果写回它自己的容器里。
 */

import { readError } from "../core/api.js";
import { toPayloads } from "../core/attachments.js";
import { authHeaders } from "../core/auth.js";
import { els } from "../core/dom.js";
import { state, isStreaming } from "../core/state.js";
import { clearPending } from "../ui/attachments.js";
import { autoResize } from "../ui/composer.js";
import {
  rememberContextUsage,
  renderContextUsage,
} from "../ui/context.js";
import { closeMentionMenu } from "../ui/mention.js";
import {
  cancelQueue,
  clearQueue,
  queueMessage,
  refundQueueToSession,
} from "../ui/queue.js";
import { followScroll, scrollToBottom } from "../ui/scroll.js";
import { closeSlashMenu } from "../ui/slash.js";
import {
  announce,
  beginStreaming,
  endStreaming,
  markConnectionError,
  setStatus,
} from "../ui/status.js";
import { toast } from "../ui/toast.js";
import {
  appendAssistantNotice,
  appendErrorBlock,
  appendReasoning,
  appendStoppedNote,
  appendText,
  appendUserMessage,
  appendToolCard,
  attachAnswerActions,
  beginAssistant,
  finalizeReasoning,
  flushAnswerRender,
  refreshTurnActions,
  stopThinking,
} from "./messages.js";
import { handleSlashCommand } from "./commands.js";
import {
  createNewSession,
  pollSessionTitleAfterTurn,
  pollTaskContinuation,
  scheduleRefreshSessionList,
} from "./session.js";
import { createToolCard, settleToolCard, updateToolCard } from "./tools.js";
import { getView } from "./views.js";

/* 中断「当前查看会话」的流式请求；该会话未在生成时为无操作。
 * 多个会话可并行生成，这里只影响正在查看的那一个，不影响其它后台会话。 */
export function abortStreaming() {
  const handle = state.streams.get(state.sessionId);
  if (!handle) {
    return;
  }
  // 发送与停止共用同一个位置：发送后立刻误触（双击）不应把刚发出的请求中止。
  if (performance.now() - handle.startedAt < STOP_GUARD_MS) {
    return;
  }
  handle.abortController?.abort();
}

const STOP_GUARD_MS = 400;

export async function sendMessage(
  rawMessage,
  { keepDraft = false, attachments = [] } = {},
) {
  const message = String(rawMessage ?? "").trim();
  const images = toPayloads(attachments);
  if (!message && images.length === 0) {
    return;
  }

  // 斜杠命令不进入对话历史，由命令模块直接处理（图片随命令一起时按普通消息处理）。
  if (images.length === 0 && message.startsWith("/")) {
    closeSlashMenu();
    closeMentionMenu();
    // 生成中保留输入，避免命令被清掉却只得到一条错误提示。
    if (isStreaming(state.sessionId)) {
      await handleSlashCommand(message);
      return;
    }
    if (!keepDraft) {
      els.input.value = "";
      autoResize();
    }
    await handleSlashCommand(message);
    return;
  }

  // 生成期间提交的消息先排队，本轮正常结束后自动发送。
  // 注意：这里只判断「当前查看的会话」是否在生成。其它会话即便在并行生成，
  // 也不影响在本会话直接发送——那会开启一条新的并行流（跨会话并行）。
  if (isStreaming(state.sessionId)) {
    if (images.length > 0) {
      toast("正在生成回复，图片需等本轮结束后再发送", "info");
      return;
    }
    // 已有排队消息时合并成一条，不丢内容。
    queueMessage(state.queued ? `${state.queued}\n${message}` : message);
    els.input.value = "";
    autoResize();
    closeMentionMenu();
    return;
  }

  // 创建会话是异步的；期间再次提交直接忽略，避免建出两个会话。
  if (state.starting) {
    return;
  }

  if (!state.sessionId) {
    state.starting = true;
    try {
      await createNewSession({ greeting: false });
    } catch (error) {
      state.starting = false;
      cancelQueue();
      markConnectionError(error);
      appendErrorBlock(`无法创建会话：${error.message}`);
      return;
    }
    state.starting = false;
  }

  const sessionId = state.sessionId;
  const view = getView(sessionId);

  view.querySelector(".welcome")?.remove();
  appendUserMessage(message, view, attachments);
  refreshTurnActions(view);
  scrollToBottom();
  if (!keepDraft) {
    els.input.value = "";
    autoResize();
    closeMentionMenu();
    clearPending();
  }

  await runTurnStream(
    sessionId,
    view,
    `/sessions/${encodeURIComponent(sessionId)}/messages/stream`,
    { message, images },
  );
}

async function runTurnStream(sessionId, view, url, payload) {
  // 进入生成状态：把本会话的流登记到全局表（按会话隔离，可多会话并行），
  // 并切换输入区为停止按钮。
  const controller = new AbortController();
  beginStreaming(sessionId, controller);
  scheduleRefreshSessionList();

  const ctx = {
    sessionId,
    view,
    current: null,
    currentText: "",
    reasoningText: "",
    sawText: false,
    aborted: false,
    completed: false,
    toolCards: [],
    toolCardsById: new Map(),
    thinkingTimer: null,
    renderTimer: 0,
    reasoningTimer: 0,
    lastAnswerRender: 0,
    lastReasoningRender: 0,
    startedAt: 0,
    reasoningStartedAt: 0,
  };
  beginAssistant(ctx);

  const viewing = () => state.sessionId === sessionId;

  try {
    const response = await fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "text/event-stream",
        ...authHeaders(),
      },
      body: JSON.stringify(payload),
      signal: controller.signal,
    });

    if (!response.ok) {
      throw new Error(await readError(response));
    }
    if (!response.body) {
      throw new Error("当前浏览器不支持流式响应");
    }

    if (viewing()) {
      setStatus("online", "本地接口在线");
    }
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
      if (viewing()) {
        announce("已停止生成");
      }
    } else {
      const detail = error?.message || String(error);
      appendErrorBlock(detail, view);
      if (viewing()) {
        markConnectionError(error);
        announce(`请求失败：${detail}`);
      }
    }
  } finally {
    stopThinking(ctx);
    finalizeReasoning(ctx);

    // 流结束（或被中断）时还在运行的工具不会再来结果，统一收尾。
    for (const card of ctx.toolCards) {
      if (card.classList.contains("is-running")) {
        settleToolCard(card);
      }
    }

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
    if (ctx.current) {
      attachAnswerActions(ctx.current, ctx.currentText);
    }

    if (ctx.aborted && !ctx.current && !ctx.sawText) {
      appendAssistantNotice("已停止生成", view);
    }

    endStreaming(sessionId);
    scheduleRefreshSessionList();

    // 处理排队消息：只在仍在查看该会话时自动续发；否则退回该会话草稿。
    if (state.queued && state.queuedSessionId === sessionId) {
      if (viewing()) {
        const next = state.queued;
        if (ctx.completed) {
          clearQueue();
          // 排队期间输入框里可能已有新草稿，自动发送时不要清掉它。
          sendMessage(next, { keepDraft: true });
        } else {
          // 被停止或出错时不替用户做决定：把排队的消息放回输入框。
          cancelQueue();
        }
      } else {
        refundQueueToSession(sessionId);
      }
    }
    refreshTurnActions(view);
  }
}

function lastUserElement(view) {
  const users = view.querySelectorAll(".message.user");
  return users.length ? users[users.length - 1] : null;
}

/* 当前视图里最后一条用户消息的文本（编辑弹窗预填用）；没有则返回 null。 */
export function lastUserMessageText() {
  if (!state.sessionId) {
    return null;
  }
  const last = lastUserElement(getView(state.sessionId));
  if (!last) {
    return null;
  }
  return last.querySelector(".bubble-text")?.textContent ?? "";
}

/* 去掉最后一条用户消息之后的所有消息节点，返回最后一条用户消息元素。 */
function clearAfterLastUser(view) {
  const lastUser = lastUserElement(view);
  if (!lastUser) {
    return null;
  }
  let node = lastUser.nextElementSibling;
  while (node) {
    const next = node.nextElementSibling;
    node.remove();
    node = next;
  }
  return lastUser;
}

/* 「重新生成」：丢弃最后一条回答（含工具调用），用原用户消息重新流式生成。 */
export async function regenerateLastAnswer() {
  const sessionId = state.sessionId;
  if (!sessionId) {
    return;
  }
  if (isStreaming(sessionId)) {
    toast("正在生成回复，稍后再试", "info");
    return;
  }
  const view = getView(sessionId);
  if (!clearAfterLastUser(view)) {
    toast("没有可重新生成的消息", "info");
    return;
  }
  await runTurnStream(
    sessionId,
    view,
    `/sessions/${encodeURIComponent(sessionId)}/regenerate/stream`,
    {},
  );
}

/* 「编辑后重发」：把最后一条用户消息改成新文本（保留原图片），从该处重新生成。 */
export async function editLastUserMessage(text) {
  const message = String(text ?? "");
  if (!message.trim()) {
    return;
  }
  const sessionId = state.sessionId;
  if (!sessionId) {
    return;
  }
  if (isStreaming(sessionId)) {
    toast("正在生成回复，稍后再试", "info");
    return;
  }
  const view = getView(sessionId);
  const lastUser = clearAfterLastUser(view);
  if (!lastUser) {
    toast("没有可编辑的消息", "info");
    return;
  }
  const bubble = lastUser.querySelector(".bubble");
  if (bubble) {
    let textEl = bubble.querySelector(".bubble-text");
    if (!textEl) {
      textEl = document.createElement("div");
      textEl.className = "bubble-text";
      bubble.prepend(textEl);
    }
    textEl.textContent = message;
  }
  await runTurnStream(
    sessionId,
    view,
    `/sessions/${encodeURIComponent(sessionId)}/regenerate/stream`,
    { message },
  );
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
      stopThinking(ctx);
      finalizeReasoning(ctx);
      // 置空前补上节流里还没渲染的增量，否则工具调用前的最后几个字会丢。
      if (ctx.current) {
        flushAnswerRender(ctx);
      }
      if (ctx.current && !ctx.currentText.trim() && !ctx.reasoningText.trim()) {
        ctx.current.remove();
      }
      if (ctx.current) {
        ctx.current.classList.remove("is-streaming");
        attachAnswerActions(ctx.current, ctx.currentText);
      }
      ctx.current = null;
      ctx.currentText = "";
      ctx.reasoningText = "";

      const card = createToolCard(event, { live: true });
      appendToolCard(card, ctx.view);
      ctx.toolCards.push(card);
      ctx.toolCardsById.set(event.id, card);
      if (state.sessionId === ctx.sessionId) {
        followScroll();
      }
      break;
    }

    case "tool_result": {
      finalizeReasoning(ctx);
      if (ctx.current) {
        flushAnswerRender(ctx);
      }
      if (ctx.current && !ctx.currentText.trim() && !ctx.reasoningText.trim()) {
        ctx.current.remove();
        ctx.current = null;
        stopThinking(ctx);
      } else if (ctx.current) {
        ctx.current.classList.remove("is-streaming");
        attachAnswerActions(ctx.current, ctx.currentText);
      }
      let card = ctx.toolCardsById.get(event.id);
      if (!card) {
        card = createToolCard({
          id: event.id,
          tool_name: "tool",
          params: {},
        }, { live: true });
        appendToolCard(card, ctx.view);
        ctx.toolCards.push(card);
        ctx.toolCardsById.set(event.id, card);
      }
      updateToolCard(card, event.content || "");
      ctx.current = null;
      ctx.currentText = "";
      ctx.reasoningText = "";
      beginAssistant(ctx);
      if (state.sessionId === ctx.sessionId) {
        followScroll();
      }
      break;
    }

    case "done": {
      const finalMessage = event.message || {};
      if (event.usage) {
        rememberContextUsage(ctx.sessionId, event.usage);
        if (state.sessionId === ctx.sessionId) {
          renderContextUsage(event.usage);
        }
      }
      ctx.completed = true;
      stopThinking(ctx);
      finalizeReasoning(ctx);
      if (!ctx.sawText) {
        if (finalMessage.content) {
          appendText(ctx, finalMessage.content);
        } else if (!ctx.reasoningText.trim()) {
          appendAssistantNotice("模型没有返回内容。", ctx.view);
        }
      } else if (!ctx.currentText.trim() && finalMessage.content) {
        appendText(ctx, finalMessage.content);
      }

      if (ctx.current) {
        flushAnswerRender(ctx);
      }
      if (state.sessionId === ctx.sessionId) {
        announce(spokenAnswer(ctx) || "回复已完成");
      }

      if (ctx.current && !ctx.currentText.trim() && !ctx.reasoningText.trim()) {
        ctx.current.remove();
      }
      if (ctx.current) {
        ctx.current.classList.remove("is-streaming");
        attachAnswerActions(ctx.current, ctx.currentText);
      }
      ctx.current = null;
      ctx.reasoningText = "";
      // 标题已后台化：done 之后按需轮询取回（仅首个回合 title_pending 为真）。
      if (event.title_pending) {
        pollSessionTitleAfterTurn(ctx.sessionId);
      }
      break;
    }

    case "queued": {
      // 上一轮还挂在 background_bash_wait：这条消息已进服务端队列，
      // 续跑完成后会自动送出（继续轮询 pending_continuation）。
      stopThinking(ctx);
      finalizeReasoning(ctx);
      if (ctx.current) {
        flushAnswerRender(ctx);
        ctx.current.classList.remove("is-streaming");
        attachAnswerActions(ctx.current, ctx.currentText);
      }
      ctx.current = null;
      ctx.currentText = "";
      ctx.reasoningText = "";
      appendAssistantNotice(
        `消息已排队（第 ${event.queue_position} 位），等后台任务完成后自动发送。`,
        ctx.view,
      );
      if (state.sessionId === ctx.sessionId) {
        announce("消息已排队，等后台任务完成后自动发送");
      }
      pollTaskContinuation(ctx.sessionId);
      break;
    }

    case "task_submitted": {
      // 后台任务已提交（立即回执）；轮询到完成后重新加载该会话的消息。
      pollTaskContinuation(ctx.sessionId);
      break;
    }

    case "task_suspended": {
      stopThinking(ctx);
      finalizeReasoning(ctx);
      if (ctx.current) {
        flushAnswerRender(ctx);
        ctx.current.classList.remove("is-streaming");
        attachAnswerActions(ctx.current, ctx.currentText);
      }
      ctx.current = null;
      ctx.currentText = "";
      ctx.reasoningText = "";
      appendAssistantNotice(
        `已提交后台任务（${event.task_id}），完成后将自动继续。`,
        ctx.view,
      );
      if (state.sessionId === ctx.sessionId) {
        announce("已提交后台任务，完成后自动继续");
      }
      pollTaskContinuation(ctx.sessionId);
      break;
    }

    case "error":
      stopThinking(ctx);
      finalizeReasoning(ctx);
      if (ctx.current) {
        if (ctx.currentText.trim() || ctx.reasoningText.trim()) {
          flushAnswerRender(ctx);
          ctx.current.classList.remove("is-streaming");
          attachAnswerActions(ctx.current, ctx.currentText);
        } else {
          ctx.current.remove();
        }
      }
      ctx.current = null;
      ctx.reasoningText = "";
      appendErrorBlock(event.detail || "请求失败", ctx.view);
      if (state.sessionId === ctx.sessionId) {
        announce(`请求失败：${event.detail || "未知错误"}`);
      }
      break;

    default:
      console.debug("未知的 SSE 事件类型", event);
  }
}
