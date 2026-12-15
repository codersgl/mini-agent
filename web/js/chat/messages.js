/* 消息气泡的 DOM 构建，以及流式文本/思考过程的增量更新。
 *
 * 所有构建函数都支持传入目标容器（某个会话的 `.session-view`）。流式渲染时用
 * `ctx.view`，历史/普通渲染时用当前显示的会话容器，从而让后台生成的会话把 DOM
 * 写进它自己的容器，不影响正在查看的别的会话。
 */

import { ASSISTANT_AVATAR, QUICK_PROMPTS } from "../core/config.js";
import { els } from "../core/dom.js";
import { escapeHtml, formatDuration } from "../core/utils.js";
import { copyMessage } from "../ui/clipboard.js";
import { followScroll, scrollToBottom } from "../ui/scroll.js";
import { setChatTitle, titleIsDefault } from "../ui/title.js";
import { renderMarkdown } from "./markdown.js";
import { createIncrementalState, renderIncrementalStream } from "./incremental.js";
import { currentView } from "./views.js";

/* 目标容器：显式传入 > 当前显示的会话容器 > #messages（兜底）。 */
export function resolveTarget(container) {
  return container ?? currentView() ?? els.messages;
}

/* 消息操作条：hover / 聚焦时出现「复制」等按钮，复制原始 Markdown 而不是渲染结果。 */
/* 消息操作条是气泡的兄弟节点，挂在 .message 下（不塞进 .bubble）。 */
function ensureMessageActions(bubble) {
  const host = bubble?.closest?.(".message") ?? bubble?.parentElement;
  if (!host) {
    return null;
  }
  let actions = host.querySelector(":scope > .message-actions");
  if (!actions) {
    actions = document.createElement("div");
    actions.className = "message-actions";
    host.append(actions);
  }
  return actions;
}

function makeMessageAction(label, title, dataKey) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "message-action";
  button.textContent = label;
  button.title = title;
  button.setAttribute("aria-label", title);
  button.dataset[dataKey] = "";
  return button;
}

function appendMessageActions(bubble, text) {
  if (!bubble || !text || !text.trim()) {
    return;
  }
  const actions = ensureMessageActions(bubble);
  if (!actions || actions.querySelector("[data-copy-message]")) {
    return;
  }
  const copy = makeMessageAction("复制", "复制消息", "copyMessage");
  copy.addEventListener("click", () => copyMessage(text, copy));
  actions.append(copy);
}

/* 给一条已渲染完成的助手消息补上操作条（流式结束后调用）。 */
export function attachAnswerActions(article, text) {
  const bubble = article?.querySelector(".bubble");
  if (bubble) {
    appendMessageActions(bubble, text);
  }
}

/* 最后一轮消息的操作入口：仅最后一条助手回答可「重新生成」，最后一条用户
 * 消息可「编辑」。每次渲染 / 流式结束后重算一遍（先清旧按钮，避免多份）。 */
export function refreshTurnActions(container) {
  const root = resolveTarget(container);
  if (!root) {
    return;
  }
  for (const button of root.querySelectorAll(
    ".message-action[data-regenerate], .message-action[data-edit-last]",
  )) {
    const bar = button.closest(".message-actions");
    button.remove();
    if (bar && !bar.children.length) {
      bar.remove();
    }
  }

  const messages = Array.from(root.querySelectorAll(".message"));
  let lastUserIndex = -1;
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    if (messages[index].classList.contains("user")) {
      lastUserIndex = index;
      break;
    }
  }
  if (lastUserIndex < 0) {
    return;
  }

  const lastUserBubble = messages[lastUserIndex].querySelector(".bubble");
  if (lastUserBubble) {
    const edit = makeMessageAction("编辑", "编辑后重发", "editLast");
    ensureMessageActions(lastUserBubble)?.append(edit);
  }

  for (let index = messages.length - 1; index > lastUserIndex; index -= 1) {
    const article = messages[index];
    if (
      !article.classList.contains("assistant") ||
      article.classList.contains("error")
    ) {
      continue;
    }
    const answer = article.querySelector(".answer");
    if (!answer || answer.querySelector(".notice")) {
      continue;
    }
    const regenerate = makeMessageAction(
      "重新生成",
      "重新生成这条回答",
      "regenerate",
    );
    ensureMessageActions(article.querySelector(".bubble")).append(regenerate);
    break;
  }
}

export function appendUserMessage(content, container, attachments = []) {
  // 第一条用户消息同时成为对话标题（图片消息没有文字时跳过）。
  if (content && titleIsDefault()) {
    setChatTitle(content);
  }

  const article = document.createElement("article");
  article.className = "message user";

  const bubble = document.createElement("div");
  bubble.className = "bubble";

  if (content) {
    const text = document.createElement("div");
    text.className = "bubble-text";
    text.textContent = content;
    bubble.append(text);
  }

  const images = Array.isArray(attachments) ? attachments : [];
  if (images.length > 0) {
    const grid = document.createElement("div");
    grid.className = "bubble-images";
    for (const attachment of images) {
      const img = document.createElement("img");
      img.className = "bubble-image";
      img.src = attachment.dataUrl || attachment.src || "";
      img.alt = attachment.name || "图片";
      img.loading = "lazy";
      grid.append(img);
    }
    bubble.append(grid);
  }

  appendMessageActions(bubble, content);
  article.append(bubble);
  resolveTarget(container).append(article);
}

export function createAssistantMessage(container) {
  const article = document.createElement("article");
  article.className = "message assistant is-streaming";
  article.innerHTML = `
    <div class="avatar" aria-hidden="true">${ASSISTANT_AVATAR}</div>
    <div class="bubble">
      <details class="reasoning" hidden>
        <summary class="reasoning-head">
          <span class="reasoning-icon" aria-hidden="true"></span>
          <span class="reasoning-title">思考过程</span>
          <span class="reasoning-state">思考中</span>
          <svg class="reasoning-chevron" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6" /></svg>
        </summary>
        <div class="reasoning-body md"></div>
      </details>
      <div class="answer md">
        <span class="thinking" aria-label="正在思考"><i></i><i></i><i></i><span class="thinking-label">思考中</span></span>
      </div>
    </div>`;
  resolveTarget(container).append(article);
  return article;
}

export function beginAssistant(ctx) {
  stopThinking(ctx);
  cancelAnswerRender(ctx);
  cancelReasoningRender(ctx);
  ctx.current = createAssistantMessage(ctx.view);
  ctx.currentText = "";
  ctx.reasoningText = "";
  ctx.lastAnswerRender = 0;
  ctx.lastReasoningRender = 0;
  // 记录已渲染过的文本与渲染模式：内容/模式未变时跳过重渲染，避免重复解析。
  ctx.renderedAnswerText = null;
  ctx.renderedAnswerFinal = null;
  ctx.answerInc = null;
  ctx.renderedReasoningText = null;
  ctx.renderedReasoningFinal = null;
  ctx.startedAt = performance.now();
  ctx.reasoningStartedAt = 0;
  ctx.thinkingTimer = window.setInterval(() => {
    const label = ctx.current?.querySelector(".thinking-label");
    if (!label) {
      stopThinking(ctx);
      return;
    }
    label.textContent = `思考中 ${formatDuration(
      performance.now() - ctx.startedAt,
    )}`;
  }, 120);
  return ctx.current;
}

export function stopThinking(ctx) {
  if (ctx.thinkingTimer) {
    window.clearInterval(ctx.thinkingTimer);
    ctx.thinkingTimer = null;
  }
}

export function appendText(ctx, text) {
  if (!text) {
    return;
  }

  const visible = ctx.view === currentView();
  if (!ctx.current) {
    beginAssistant(ctx);
  }

  stopThinking(ctx);
  ctx.currentText += text;
  finalizeReasoning(ctx);
  ctx.sawText = true;
  scheduleAnswerRender(ctx);

  if (visible) {
    followScroll();
  }
}

export function appendReasoning(ctx, text) {
  if (!text) {
    return;
  }

  const visible = ctx.view === currentView();
  if (!ctx.current) {
    beginAssistant(ctx);
  }

  stopThinking(ctx);
  ctx.current.querySelector(".answer .thinking")?.remove();
  ctx.reasoningText += text;
  if (!ctx.reasoningStartedAt) {
    ctx.reasoningStartedAt = performance.now();
  }

  const panel = ctx.current.querySelector(".reasoning");
  panel.hidden = false;
  panel.open = true;
  panel.classList.add("is-live");
  panel.querySelector(".reasoning-state").textContent = "思考中";
  scheduleReasoningRender(ctx);

  if (visible) {
    followScroll();
  }
}

export function finalizeReasoning(ctx, { collapse = false } = {}) {
  const panel = ctx.current?.querySelector(".reasoning");
  if (!panel || panel.hidden || panel.classList.contains("is-done")) {
    return;
  }

  flushReasoningRender(ctx);

  const elapsed =
    performance.now() - (ctx.reasoningStartedAt || ctx.startedAt);
  const text = ctx.reasoningText.trim();

  panel.classList.remove("is-live");
  panel.classList.add("is-done");
  panel.querySelector(".reasoning-state").textContent = `已思考 ${formatDuration(
    elapsed,
  )}`;

  if (collapse || text.length > 220) {
    panel.open = false;
  }
}

/* 用节流合并高频 delta，避免每个增量都整段重渲染（约 12 次/秒上限）。 */
const RENDER_INTERVAL_MS = 80;

/* 文本越长，整段重渲染的单次成本越高；据此自适应拉长渲染间隔，
 * 把长回答的总解析成本从近似 O(n²) 压到一个可接受的范围。 */
function renderIntervalFor(length) {
  if (length <= 4000) {
    return RENDER_INTERVAL_MS;
  }
  return Math.min(400, RENDER_INTERVAL_MS + Math.floor(length / 80));
}

function scheduleAnswerRender(ctx) {
  if (ctx.renderTimer) {
    return;
  }
  const interval = renderIntervalFor(ctx.currentText.length);
  const wait = Math.max(0, interval - (performance.now() - ctx.lastAnswerRender));
  ctx.renderTimer = window.setTimeout(() => {
    ctx.renderTimer = 0;
    ctx.lastAnswerRender = performance.now();
    // 流式过程中的间或渲染：跳过高亮/公式（streaming 模式），保持流畅。
    renderAnswer(ctx);
  }, wait);
}

/* 边界/结束时做一次“最终”渲染：补上代码高亮与 KaTeX 公式。 */
export function flushAnswerRender(ctx) {
  cancelAnswerRender(ctx);
  ctx.lastAnswerRender = performance.now();
  renderAnswer(ctx, true);
}

function cancelAnswerRender(ctx) {
  if (ctx.renderTimer) {
    window.clearTimeout(ctx.renderTimer);
    ctx.renderTimer = 0;
  }
}

function renderAnswer(ctx, final = false) {
  const answer = ctx.current?.querySelector(".answer");
  if (!answer) {
    return;
  }
  // 内容与渲染模式都没变就不必重复解析整段 Markdown。
  if (
    ctx.renderedAnswerText === ctx.currentText &&
    ctx.renderedAnswerFinal === final
  ) {
    return;
  }
  ctx.renderedAnswerText = ctx.currentText;
  ctx.renderedAnswerFinal = final;

  if (final) {
    // 收尾：整段全量渲染（含代码高亮与 KaTeX），并作废增量状态，保证最终结果正确。
    ctx.answerInc = null;
    answer.innerHTML = renderMarkdown(ctx.currentText, { streaming: false });
    return;
  }

  // 流式过程：只重建发生变化的尾部块，稳定块保持不动，避免整段 DOM 重建 + 重排。
  if (!ctx.answerInc) {
    // 首次渲染时清掉 “思考中” 占位符，并建立增量状态。
    answer.replaceChildren();
    ctx.answerInc = createIncrementalState();
  }
  renderIncrementalStream(answer, ctx.currentText, ctx.answerInc);
}

function scheduleReasoningRender(ctx) {
  if (ctx.reasoningTimer) {
    return;
  }
  const interval = renderIntervalFor(ctx.reasoningText.length);
  const wait = Math.max(
    0,
    interval - (performance.now() - ctx.lastReasoningRender),
  );
  ctx.reasoningTimer = window.setTimeout(() => {
    ctx.reasoningTimer = 0;
    ctx.lastReasoningRender = performance.now();
    renderReasoning(ctx);
  }, wait);
}

function flushReasoningRender(ctx) {
  if (ctx.reasoningTimer) {
    window.clearTimeout(ctx.reasoningTimer);
    ctx.reasoningTimer = 0;
  }
  ctx.lastReasoningRender = performance.now();
  renderReasoning(ctx, true);
}

function cancelReasoningRender(ctx) {
  if (ctx.reasoningTimer) {
    window.clearTimeout(ctx.reasoningTimer);
    ctx.reasoningTimer = 0;
  }
}

function renderReasoning(ctx, final = false) {
  const body = ctx.current?.querySelector(".reasoning-body");
  if (!body) {
    return;
  }
  if (
    ctx.renderedReasoningText === ctx.reasoningText &&
    ctx.renderedReasoningFinal === final
  ) {
    return;
  }
  ctx.renderedReasoningText = ctx.reasoningText;
  ctx.renderedReasoningFinal = final;
  body.innerHTML = renderMarkdown(ctx.reasoningText, { streaming: !final });
}

export function appendStoppedNote(ctx) {
  const answer = ctx.current?.querySelector(".answer");
  if (!answer) {
    return;
  }
  const note = document.createElement("p");
  note.className = "notice";
  note.textContent = "已停止生成";
  answer.append(note);
}

export function appendAssistantStatic(content, reasoning = "", container) {
  const article = createAssistantMessage(container);
  article.classList.remove("is-streaming");
  article.querySelector(".answer").innerHTML = renderMarkdown(content);

  if (reasoning) {
    const panel = article.querySelector(".reasoning");
    panel.hidden = false;
    panel.classList.add("is-done");
    panel.querySelector(".reasoning-state").textContent = "已思考";
    panel.querySelector(".reasoning-body").innerHTML = renderMarkdown(reasoning);
    panel.open = false;
  }
  attachAnswerActions(article, content);
}

/* 压缩后的历史分隔标记，避免恢复会话时看起来像凭空少了内容。 */
export function appendContextMarker(text = "此前对话已压缩为摘要", container) {
  const marker = document.createElement("div");
  marker.className = "context-marker";
  marker.textContent = text;
  resolveTarget(container).append(marker);
}

export function appendAssistantNotice(text, container) {
  const article = createAssistantMessage(container);
  article.classList.remove("is-streaming");
  article.querySelector(".answer").innerHTML = `<p class="notice">${escapeHtml(
    text,
  )}</p>`;
}

export function appendErrorBlock(detail, container) {
  const article = document.createElement("article");
  article.className = "message assistant error";
  article.innerHTML = `
    <div class="avatar" aria-hidden="true">!</div>
    <div class="bubble">
      <div class="error-title">请求失败</div>
      <div class="error-detail"></div>
    </div>`;
  article.querySelector(".error-detail").textContent = detail || "未知错误";
  const target = resolveTarget(container);
  target.append(article);
  if (target === currentView()) {
    scrollToBottom();
  }
}

/* 连续的工具调用归到同一条时间线里：相邻的卡片共用一个容器。 */
export function appendToolCard(card, container) {
  const target = resolveTarget(container);
  let run = target.lastElementChild;
  if (!run || !run.classList.contains("tool-run")) {
    run = document.createElement("div");
    run.className = "tool-run";
    target.append(run);
  }
  run.append(card);
}

export function clearMessages({ welcome = false, container } = {}) {
  const target = resolveTarget(container);
  target.replaceChildren();
  setChatTitle("");
  if (welcome) {
    showWelcome(target);
  }
}

export function showWelcome(container) {
  const target = resolveTarget(container);
  const fragment = els.welcomeTemplate.content.cloneNode(true);
  const grid = fragment.querySelector(".welcome-grid");
  if (grid) {
    for (const prompt of QUICK_PROMPTS) {
      grid.append(createWelcomeCard(prompt));
    }
  }
  target.append(fragment);
}

function createWelcomeCard(prompt) {
  const card = document.createElement("button");
  card.className = "welcome-card";
  card.type = "button";
  card.dataset.prompt = prompt.prompt;

  const title = document.createElement("strong");
  title.textContent = prompt.cardTitle;

  const body = document.createElement("span");
  body.textContent = prompt.cardBody;

  card.append(title, body);
  return card;
}
