/* 输入框尺寸、焦点、快捷提示词与按会话保存的草稿。 */

import { els } from "../core/dom.js";
import { state } from "../core/state.js";
import { closeSidebar } from "./sidebar.js";

/* 每个会话各自的输入框草稿：切换会话时保存/恢复，避免串台或丢字。 */
const drafts = new Map();
const MAX_DRAFTS = 200;

function setDraft(sessionId, text) {
  drafts.delete(sessionId);
  drafts.set(sessionId, text);
  while (drafts.size > MAX_DRAFTS) {
    drafts.delete(drafts.keys().next().value);
  }
}

export function autoResize() {
  els.input.style.height = "auto";
  els.input.style.height = `${Math.min(els.input.scrollHeight, 180)}px`;
}

export function focusInput() {
  if (window.matchMedia("(pointer: fine)").matches) {
    els.input.focus();
  }
}

export function usePrompt(text) {
  els.input.value = text;
  if (state.sessionId) {
    setDraft(state.sessionId, text);
  }
  autoResize();
  closeSidebar();
  els.input.focus();
}

/* 保存当前输入框内容到某个会话的草稿。 */
export function saveDraft(sessionId) {
  if (!sessionId) {
    return;
  }
  setDraft(sessionId, els.input.value);
}

/* 把某个会话的草稿恢复到输入框。 */
export function restoreDraft(sessionId) {
  els.input.value = sessionId ? (drafts.get(sessionId) ?? "") : "";
  autoResize();
}

/* 某会话是否有非空草稿（用于判断“空会话”能否安全清理）。 */
export function hasDraft(sessionId) {
  return Boolean((sessionId ? (drafts.get(sessionId) ?? "") : "").trim());
}

/* 把一段文本并入某会话的草稿；若该会话正在显示且输入框为空，直接回填。 */
export function appendDraft(sessionId, text) {
  if (!sessionId || !text) {
    return;
  }
  const existing = drafts.get(sessionId) ?? "";
  const merged = existing ? `${text}\n${existing}` : text;
  setDraft(sessionId, merged);
  if (sessionId === state.sessionId && !els.input.value.trim()) {
    els.input.value = merged;
    autoResize();
  }
}
