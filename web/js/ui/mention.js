/* `@` 文件提及菜单：输入 @ 后按查询搜索当前会话工作区的文件，键盘选择后回填路径。 */

import { api } from "../core/api.js";
import { els } from "../core/dom.js";
import { applyMention, extractMentionQuery } from "../core/mention.js";
import { isStreaming, state } from "../core/state.js";
import { autoResize } from "./composer.js";

const SEARCH_DEBOUNCE_MS = 120;

let entries = [];
let activeIndex = 0;
let currentMention = null;
let requestSeq = 0;
let debounceTimer = 0;

export function initMentionMenu() {
  els.mentionMenu.addEventListener("mousedown", (event) => {
    // 保持输入框焦点，避免 click 前菜单被 blur 收起。
    event.preventDefault();
  });

  els.mentionMenu.addEventListener("click", (event) => {
    const item = event.target.closest("[data-mention-index]");
    if (item) {
      selectMention(Number(item.dataset.mentionIndex));
    }
  });

  document.addEventListener("click", (event) => {
    if (
      !els.mentionMenu.hidden &&
      !els.mentionMenu.contains(event.target) &&
      event.target !== els.input
    ) {
      closeMentionMenu();
    }
  });
}

export function updateMentionMenu() {
  const text = els.input.value;
  const caret = els.input.selectionStart ?? text.length;
  const mention =
    !state.sessionId || isStreaming(state.sessionId)
      ? null
      : extractMentionQuery(text, caret);
  if (!mention) {
    closeMentionMenu();
    return;
  }

  currentMention = mention;
  // 每次输入都让之前的请求作废；稍作防抖后再查，避免逐字请求。
  const seq = ++requestSeq;
  window.clearTimeout(debounceTimer);
  debounceTimer = window.setTimeout(() => {
    void searchFiles(mention.query, seq);
  }, SEARCH_DEBOUNCE_MS);
  if (els.mentionMenu.hidden) {
    showMessage("正在搜索文件…", "mention-hint");
  }
}

export function closeMentionMenu() {
  window.clearTimeout(debounceTimer);
  debounceTimer = 0;
  requestSeq += 1;
  els.mentionMenu.hidden = true;
  els.mentionMenu.replaceChildren();
  entries = [];
  activeIndex = 0;
  currentMention = null;
}

export function isMentionMenuOpen() {
  return !els.mentionMenu.hidden;
}

/* 返回 true 表示按键已由菜单消费，调用方不要再处理。 */
export function handleMentionKey(event) {
  if (els.mentionMenu.hidden) {
    return false;
  }
  if (event.key === "Escape") {
    event.preventDefault();
    closeMentionMenu();
    return true;
  }
  if (entries.length === 0) {
    return false;
  }
  if (event.key === "ArrowDown" || event.key === "ArrowUp") {
    event.preventDefault();
    moveSelection(event.key === "ArrowDown" ? 1 : -1);
    return true;
  }
  if (event.key === "Enter" || event.key === "Tab") {
    event.preventDefault();
    selectMention(activeIndex);
    return true;
  }
  return false;
}

async function searchFiles(query, seq) {
  const sessionId = state.sessionId;
  if (!sessionId) {
    return;
  }
  try {
    const params = new URLSearchParams({ q: query, limit: "50" });
    const response = await api(
      `/sessions/${encodeURIComponent(sessionId)}/files?${params}`,
    );
    const data = await response.json();
    if (seq !== requestSeq || sessionId !== state.sessionId) {
      return;
    }
    entries = Array.isArray(data.entries) ? data.entries : [];
    activeIndex = 0;
    renderEntries(Boolean(data.truncated));
  } catch (_) {
    if (seq === requestSeq) {
      closeMentionMenu();
    }
  }
}

function showMessage(text, className) {
  const row = document.createElement("div");
  row.className = className;
  row.textContent = text;
  els.mentionMenu.replaceChildren(row);
  els.mentionMenu.hidden = false;
}

function renderEntries(truncated) {
  if (entries.length === 0) {
    showMessage("没有匹配的文件");
    return;
  }
  els.mentionMenu.replaceChildren(
    ...entries.map((entry, index) => createItem(entry, index)),
  );
  if (truncated) {
    const hint = document.createElement("div");
    hint.className = "mention-hint";
    hint.textContent = "结果较多，仅显示前 50 条";
    els.mentionMenu.append(hint);
  }
  els.mentionMenu.hidden = false;
}

function createItem(entry, index) {
  const path = String(entry.path ?? "");
  const slash = path.lastIndexOf("/");
  const dir = slash >= 0 ? path.slice(0, slash + 1) : "";
  const name = slash >= 0 ? path.slice(slash + 1) : path;

  const item = document.createElement("button");
  item.type = "button";
  item.className = "mention-item";
  item.role = "option";
  item.dataset.mentionIndex = String(index);
  item.setAttribute("aria-selected", index === activeIndex ? "true" : "false");
  if (index === activeIndex) {
    item.classList.add("is-active");
  }

  const pathEl = document.createElement("span");
  pathEl.className = "mention-path";
  if (dir) {
    const dirEl = document.createElement("span");
    dirEl.className = "mention-dir";
    dirEl.textContent = dir;
    pathEl.append(dirEl);
  }
  const nameEl = document.createElement("span");
  nameEl.className = "mention-name";
  nameEl.textContent = name;
  pathEl.append(nameEl);

  item.append(pathEl);
  return item;
}

function moveSelection(delta) {
  if (entries.length === 0) {
    return;
  }
  activeIndex = (activeIndex + delta + entries.length) % entries.length;
  for (const item of els.mentionMenu.querySelectorAll("[data-mention-index]")) {
    const index = Number(item.dataset.mentionIndex);
    const selected = index === activeIndex;
    item.classList.toggle("is-active", selected);
    item.setAttribute("aria-selected", selected ? "true" : "false");
  }
  els.mentionMenu
    .querySelector(".mention-item.is-active")
    ?.scrollIntoView({ block: "nearest" });
}

function selectMention(index) {
  const entry = entries[index];
  if (!entry || !currentMention) {
    return;
  }
  const result = applyMention(els.input.value, currentMention, entry.path);
  els.input.value = result.text;
  els.input.setSelectionRange(result.caret, result.caret);
  closeMentionMenu();
  autoResize();
  els.input.focus();
}
