const STORAGE_KEYS = {
  session: "mini-agent:session",
  theme: "mini-agent:theme",
};

const DEFAULT_HINT = "本地接口 · 工具调用实时可见";
const ASSISTANT_AVATAR = `
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true">
    <path d="M12 3v18M4.2 7.5l15.6 9M19.8 7.5l-15.6 9" />
  </svg>`;

const state = {
  sessionId: null,
  streaming: false,
};

const els = {
  sidebar: document.querySelector("#sidebar"),
  scrim: document.querySelector("#scrim"),
  menuToggle: document.querySelector("#menuToggle"),
  newChat: document.querySelector("#newChat"),
  sessionId: document.querySelector("#sessionId"),
  copySession: document.querySelector("#copySession"),
  resetChat: document.querySelector("#resetChat"),
  themeToggle: document.querySelector("#themeToggle"),
  statusDot: document.querySelector("#statusDot"),
  statusText: document.querySelector("#statusText"),
  messages: document.querySelector("#messages"),
  composer: document.querySelector("#composer"),
  input: document.querySelector("#input"),
  send: document.querySelector("#send"),
  composerHint: document.querySelector("#composerHint"),
  toasts: document.querySelector("#toasts"),
  welcomeTemplate: document.querySelector("#welcomeTemplate"),
};

init();

async function init() {
  bindEvents();
  applyTheme(document.documentElement.dataset.theme || "light", false);
  setSessionLabel(null);
  setStatus("connecting", "正在连接");
  showWelcome();
  autoResize();
  await bootstrapSession();
}

/* ------------------------------------------------------------------ */
/* Boot and session lifecycle                                          */
/* ------------------------------------------------------------------ */

async function bootstrapSession() {
  const stored = readStorage(STORAGE_KEYS.session);
  if (stored) {
    state.sessionId = stored;
    setSessionLabel(stored);
    setStatus("connecting", "恢复会话");

    try {
      const response = await api(`/sessions/${encodeURIComponent(stored)}/messages`);
      renderHistory(await response.json());
      setStatus("online", "本地接口在线");
    } catch (error) {
      markConnectionError(error);
      appendErrorBlock(`无法恢复会话：${error.message}`);
    }
    return;
  }

  try {
    await createNewSession({ greeting: false });
  } catch (error) {
    markConnectionError(error);
    appendErrorBlock(`无法创建会话：${error.message}`);
  }
}

async function createNewSession({ greeting = true } = {}) {
  const response = await api("/sessions", { method: "POST" });
  const data = await response.json();
  if (!data || !data.session_id) {
    throw new Error("服务端没有返回 session_id");
  }

  state.sessionId = data.session_id;
  writeStorage(STORAGE_KEYS.session, state.sessionId);
  setSessionLabel(state.sessionId);
  clearMessages({ welcome: true });
  setStatus("online", "本地接口在线");

  if (greeting) {
    toast("已开始新对话");
  }
  focusInput();
}

async function newChat() {
  if (state.streaming) {
    return;
  }

  closeSidebar();
  try {
    await createNewSession();
  } catch (error) {
    markConnectionError(error);
    toast(`创建会话失败：${error.message}`, "error");
  }
}

async function resetSession() {
  if (!state.sessionId || state.streaming) {
    return;
  }

  try {
    await api(`/sessions/${encodeURIComponent(state.sessionId)}/reset`, {
      method: "POST",
    });
    clearMessages({ welcome: true });
    toast("上下文已清空");
    focusInput();
  } catch (error) {
    markConnectionError(error);
    toast(`重置失败：${error.message}`, "error");
  }
}

function setSessionLabel(sessionId) {
  if (!sessionId) {
    els.sessionId.textContent = "—";
    els.sessionId.removeAttribute("title");
    els.copySession.disabled = true;
    els.resetChat.disabled = true;
    return;
  }

  els.sessionId.textContent =
    sessionId.length > 14 ? `${sessionId.slice(0, 12)}…` : sessionId;
  els.sessionId.title = sessionId;
  els.copySession.disabled = false;
  els.resetChat.disabled = state.streaming;
}

/* ------------------------------------------------------------------ */
/* API transport                                                       */
/* ------------------------------------------------------------------ */

async function api(path, options = {}) {
  const { headers, ...rest } = options;
  const response = await fetch(path, {
    ...rest,
    headers: {
      Accept: "application/json",
      ...(options.body ? { "Content-Type": "application/json" } : {}),
      ...(headers || {}),
    },
  });

  if (!response.ok) {
    const error = new Error(await readError(response));
    error.status = response.status;
    throw error;
  }
  return response;
}

async function readError(response) {
  let detail = `HTTP ${response.status}`;
  try {
    const data = await response.json();
    if (data && data.detail) {
      detail =
        typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
    }
  } catch (_) {
    // Non-JSON error body: keep the HTTP status.
  }
  return detail;
}

function markConnectionError(error) {
  if (error instanceof TypeError) {
    setStatus("offline", "无法连接本地接口");
  } else {
    setStatus("online", "接口返回错误");
  }
}

/* ------------------------------------------------------------------ */
/* Sending and streaming                                               */
/* ------------------------------------------------------------------ */

async function sendMessage(rawMessage) {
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
    sawText: false,
    toolCards: new Map(),
  };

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
    markConnectionError(error);
    appendErrorBlock(error?.message || String(error));
  } finally {
    if (ctx.current && !ctx.currentText.trim()) {
      ctx.current.remove();
    }
    if (ctx.current) {
      ctx.current.classList.remove("is-streaming");
    }
    setStreaming(false);
  }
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

    case "tool_call": {
      const stick = isNearBottom();
      if (ctx.current && !ctx.currentText.trim()) {
        ctx.current.remove();
      }
      if (ctx.current) {
        ctx.current.classList.remove("is-streaming");
      }
      ctx.current = null;
      ctx.currentText = "";

      const card = createToolCard(event);
      els.messages.append(card);
      ctx.toolCards.set(event.id, card);
      if (stick) {
        scrollToBottom();
      }
      break;
    }

    case "tool_result": {
      const stick = isNearBottom();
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
      if (stick) {
        scrollToBottom();
      }
      break;
    }

    case "done": {
      const finalMessage = event.message || {};
      if (!ctx.sawText) {
        if (finalMessage.content) {
          appendText(ctx, finalMessage.content);
        } else {
          appendAssistantNotice("模型没有返回内容。");
        }
      } else if (!ctx.current && finalMessage.content) {
        appendText(ctx, finalMessage.content);
      }

      if (ctx.current) {
        ctx.current.classList.remove("is-streaming");
      }
      ctx.current = null;
      break;
    }

    case "error":
      if (ctx.current) {
        if (ctx.currentText.trim()) {
          ctx.current.classList.remove("is-streaming");
        } else {
          ctx.current.remove();
        }
      }
      ctx.current = null;
      appendErrorBlock(event.detail || "请求失败");
      break;

    default:
      console.debug("未知的 SSE 事件类型", event);
  }
}

function appendText(ctx, text) {
  if (!text) {
    return;
  }

  const stick = isNearBottom();
  if (!ctx.current) {
    ctx.current = createAssistantMessage();
    ctx.currentText = "";
  }

  ctx.currentText += text;
  ctx.current.querySelector(".md").innerHTML = renderMarkdown(ctx.currentText);
  ctx.sawText = true;

  if (stick) {
    scrollToBottom();
  }
}

/* ------------------------------------------------------------------ */
/* Message rendering                                                   */
/* ------------------------------------------------------------------ */

function appendUserMessage(content) {
  const article = document.createElement("article");
  article.className = "message user";

  const bubble = document.createElement("div");
  bubble.className = "bubble";
  bubble.textContent = content;

  article.append(bubble);
  els.messages.append(article);
}

function createAssistantMessage() {
  const article = document.createElement("article");
  article.className = "message assistant is-streaming";
  article.innerHTML = `
    <div class="avatar" aria-hidden="true">${ASSISTANT_AVATAR}</div>
    <div class="bubble">
      <div class="md">
        <span class="thinking" aria-label="正在思考"><i></i><i></i><i></i></span>
      </div>
    </div>`;
  els.messages.append(article);
  return article;
}

function appendAssistantStatic(content) {
  const article = createAssistantMessage();
  article.classList.remove("is-streaming");
  article.querySelector(".md").innerHTML = renderMarkdown(content);
}

function appendAssistantNotice(text) {
  const article = createAssistantMessage();
  article.classList.remove("is-streaming");
  article.querySelector(".md").innerHTML = `<p class="notice">${escapeHtml(
    text,
  )}</p>`;
}

function appendErrorBlock(detail) {
  const article = document.createElement("article");
  article.className = "message assistant error";
  article.innerHTML = `
    <div class="avatar" aria-hidden="true">!</div>
    <div class="bubble">
      <div class="error-title">请求失败</div>
      <div class="error-detail"></div>
    </div>`;
  article.querySelector(".error-detail").textContent = detail || "未知错误";
  els.messages.append(article);
  scrollToBottom();
}

function createToolCard(call, result) {
  const card = document.createElement("div");
  card.className = "tool-call is-running";
  card.dataset.toolId = call.id || "";
  card.innerHTML = `
    <div class="tool-head">
      <span class="tool-glyph" aria-hidden="true">&gt;_</span>
      <span class="tool-name"></span>
      <span class="tool-state">运行中</span>
    </div>
    <pre class="tool-params"></pre>
    <div class="tool-result" hidden></div>`;

  card.querySelector(".tool-name").textContent = call.tool_name || "unknown";
  const params = call.params || {};
  card.querySelector(".tool-params").textContent =
    Object.keys(params).length > 0 ? JSON.stringify(params, null, 2) : "（无参数）";

  if (result !== undefined) {
    updateToolCard(card, result);
  }
  return card;
}

function updateToolCard(card, content) {
  const text = typeof content === "string" ? content : JSON.stringify(content);
  const failed = /^Tool '.*' failed:/.test(text);

  card.classList.remove("is-running");
  card.classList.toggle("is-error", failed);
  card.querySelector(".tool-state").textContent = failed ? "失败" : "完成";

  const resultEl = card.querySelector(".tool-result");
  resultEl.hidden = false;

  let pre = resultEl.querySelector("pre");
  if (!pre) {
    const label = document.createElement("div");
    label.className = "tool-result-label";
    label.textContent = "输出";
    pre = document.createElement("pre");
    resultEl.append(label, pre);
  }
  pre.textContent = text || "（无输出）";
}

function renderHistory(messages) {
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
          card.querySelector(".tool-state").textContent = "未完成";
        }
        els.messages.append(card);
      }
    }
  }

  scrollToBottom();
}

function clearMessages({ welcome = false } = {}) {
  els.messages.replaceChildren();
  if (welcome) {
    showWelcome();
  }
}

function showWelcome() {
  const fragment = els.welcomeTemplate.content.cloneNode(true);
  els.messages.append(fragment);
}

/* ------------------------------------------------------------------ */
/* Lightweight Markdown renderer                                       */
/* ------------------------------------------------------------------ */

function renderMarkdown(text) {
  const lines = String(text ?? "").split("\n");
  let html = "";
  let inCode = false;
  let codeLang = "";
  let codeLines = [];
  let textLines = [];

  const flushText = () => {
    if (textLines.length === 0) {
      return;
    }
    html += renderTextBlock(textLines.join("\n"));
    textLines = [];
  };

  for (const line of lines) {
    const fence = line.match(/^```(.*)$/);
    if (fence) {
      flushText();
      if (inCode) {
        html += renderCodeBlock(codeLines.join("\n"), codeLang);
        inCode = false;
        codeLang = "";
        codeLines = [];
      } else {
        inCode = true;
        codeLang = fence[1].trim();
      }
      continue;
    }

    if (inCode) {
      codeLines.push(line);
    } else {
      textLines.push(line);
    }
  }

  if (inCode) {
    html += renderCodeBlock(codeLines.join("\n"), codeLang);
  } else {
    flushText();
  }

  return html;
}

function renderTextBlock(block) {
  if (!block.trim()) {
    return "";
  }

  const pieces = block.split(/(`[^`\n]+`)/g);
  let html = "";

  for (const piece of pieces) {
    if (!piece) {
      continue;
    }
    if (piece.startsWith("`") && piece.endsWith("`") && piece.length >= 2) {
      html += `<code class="inline-code">${escapeHtml(piece.slice(1, -1))}</code>`;
    } else {
      html += renderInline(piece);
    }
  }

  return html
    .split(/\n{2,}/)
    .map((paragraph) => `<p>${paragraph.replace(/\n/g, "<br>")}</p>`)
    .join("");
}

function renderInline(text) {
  let html = escapeHtml(text);

  html = html.replace(
    /\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g,
    '<a href="$2" target="_blank" rel="noreferrer noopener">$1</a>',
  );
  html = html.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  html = html.replace(/(^|[^\w])\*([^*\n]+)\*/g, "$1<em>$2</em>");

  return html;
}

function renderCodeBlock(code, lang) {
  const language =
    String(lang || "")
      .replace(/[^\w+#.-]/g, "")
      .slice(0, 24) || "text";

  return `
    <div class="code-block">
      <div class="code-head">
        <span>${escapeHtml(language)}</span>
        <button class="copy-button" type="button" data-copy>复制</button>
      </div>
      <pre><code>${escapeHtml(code)}</code></pre>
    </div>`;
}

function escapeHtml(value) {
  return String(value).replace(
    /[&<>"']/g,
    (character) =>
      ({
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#39;",
      })[character],
  );
}

/* ------------------------------------------------------------------ */
/* UI state and interactions                                           */
/* ------------------------------------------------------------------ */

function setStreaming(value) {
  state.streaming = value;
  els.send.disabled = value;
  els.send.classList.toggle("is-busy", value);
  els.send.setAttribute("aria-label", value ? "正在生成回复" : "发送消息");
  els.resetChat.disabled = value || !state.sessionId;
  els.newChat.disabled = value;
  els.composerHint.textContent = value
    ? "Agent 正在执行，请稍候…"
    : DEFAULT_HINT;
  document.body.classList.toggle("is-streaming", value);
}

function setStatus(kind, text) {
  els.statusDot.className = `status-dot ${kind}`;
  els.statusText.textContent = text;
}

function autoResize() {
  els.input.style.height = "auto";
  els.input.style.height = `${Math.min(els.input.scrollHeight, 180)}px`;
}

function isNearBottom() {
  const element = els.messages;
  return element.scrollHeight - element.scrollTop - element.clientHeight < 160;
}

function scrollToBottom() {
  els.messages.scrollTop = els.messages.scrollHeight;
}

function focusInput() {
  if (window.matchMedia("(pointer: fine)").matches) {
    els.input.focus();
  }
}

function applyTheme(theme, persist = true) {
  const next = theme === "dark" ? "dark" : "light";
  document.documentElement.dataset.theme = next;
  if (persist) {
    writeStorage(STORAGE_KEYS.theme, next);
  }

  const label = next === "dark" ? "切换到亮色主题" : "切换到暗色主题";
  els.themeToggle.setAttribute("aria-label", label);
  els.themeToggle.title = label;
}

function openSidebar() {
  els.sidebar.classList.add("open");
  els.scrim.classList.add("visible");
  els.menuToggle.setAttribute("aria-expanded", "true");
  els.menuToggle.setAttribute("aria-label", "关闭侧栏");
}

function closeSidebar() {
  els.sidebar.classList.remove("open");
  els.scrim.classList.remove("visible");
  els.menuToggle.setAttribute("aria-expanded", "false");
  els.menuToggle.setAttribute("aria-label", "打开侧栏");
}

function usePrompt(text) {
  els.input.value = text;
  autoResize();
  closeSidebar();
  els.input.focus();
}

function toast(message, kind = "info") {
  const node = document.createElement("div");
  node.className = `toast ${kind}`;
  node.textContent = message;
  els.toasts.append(node);

  const delay = kind === "error" ? 4200 : 2600;
  window.setTimeout(() => {
    node.classList.add("leaving");
    window.setTimeout(() => node.remove(), 320);
  }, delay);
}

async function copySessionId() {
  if (!state.sessionId) {
    return;
  }
  const copied = await copyText(state.sessionId);
  toast(copied ? "会话 ID 已复制" : "复制失败", copied ? "info" : "error");
}

async function copyCode(codeElement, button) {
  const copied = await copyText(codeElement.textContent || "");
  if (!copied) {
    toast("复制失败", "error");
    return;
  }

  const original = button.textContent;
  button.textContent = "已复制";
  window.setTimeout(() => {
    button.textContent = original;
  }, 1400);
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch (_) {
    // Fall through to the legacy path (e.g. non-secure contexts).
  }

  const area = document.createElement("textarea");
  area.value = text;
  area.setAttribute("readonly", "");
  area.style.position = "fixed";
  area.style.opacity = "0";
  document.body.append(area);
  area.select();

  let copied = false;
  try {
    copied = document.execCommand("copy");
  } catch (_) {
    copied = false;
  }
  area.remove();
  return copied;
}

function readStorage(key) {
  try {
    return window.localStorage.getItem(key);
  } catch (_) {
    return null;
  }
}

function writeStorage(key, value) {
  try {
    window.localStorage.setItem(key, value);
  } catch (_) {
    // Storage can be unavailable in private modes; the UI still works.
  }
}

/* ------------------------------------------------------------------ */
/* Event wiring                                                        */
/* ------------------------------------------------------------------ */

function bindEvents() {
  els.composer.addEventListener("submit", (event) => {
    event.preventDefault();
    sendMessage(els.input.value);
  });

  els.input.addEventListener("keydown", (event) => {
    if (
      event.key === "Enter" &&
      !event.shiftKey &&
      !event.isComposing &&
      event.keyCode !== 229
    ) {
      event.preventDefault();
      els.composer.requestSubmit();
    }
  });

  els.input.addEventListener("input", autoResize);

  els.newChat.addEventListener("click", newChat);
  els.resetChat.addEventListener("click", resetSession);
  els.copySession.addEventListener("click", copySessionId);

  els.themeToggle.addEventListener("click", () => {
    const current = document.documentElement.dataset.theme;
    applyTheme(current === "dark" ? "light" : "dark");
  });

  els.menuToggle.addEventListener("click", () => {
    if (els.sidebar.classList.contains("open")) {
      closeSidebar();
    } else {
      openSidebar();
    }
  });

  els.scrim.addEventListener("click", closeSidebar);

  document.addEventListener("click", (event) => {
    const prompt = event.target.closest("[data-prompt]");
    if (prompt) {
      event.preventDefault();
      usePrompt(prompt.dataset.prompt || "");
      return;
    }

    const copyButton = event.target.closest("[data-copy]");
    if (copyButton) {
      event.preventDefault();
      const code = copyButton.closest(".code-block")?.querySelector("code");
      if (code) {
        copyCode(code, copyButton);
      }
    }
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      closeSidebar();
    }
    const target = event.target;
    const typing =
      target instanceof HTMLElement &&
      (target.matches("input, textarea") || target.isContentEditable);
    if (
      (event.metaKey || event.ctrlKey) &&
      event.key.toLowerCase() === "k" &&
      !typing &&
      !state.streaming
    ) {
      event.preventDefault();
      newChat();
    }
  });

  window.addEventListener("resize", () => {
    if (window.innerWidth > 820) {
      closeSidebar();
    }
  });
}
