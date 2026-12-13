/* 连接状态、生成状态与重置确认的界面反馈。 */

import { STREAMING_PLACEHOLDER } from "../core/config.js";
import { els } from "../core/dom.js";
import { state } from "../core/state.js";

const IDLE_PLACEHOLDER = els.input.placeholder;
const RESET_LABEL = els.resetChat.querySelector("span").textContent;
const RESET_CONFIRM_LABEL = "再点一次确认清空";
const RESET_CONFIRM_MS = 4000;

let resetTimer = 0;

export function setStreaming(value) {
  // 停止按钮即将隐藏，先记住焦点是否在它上面，结束后还给输入框。
  const focusWasOnStop = !value && document.activeElement === els.stop;
  // 发送按钮即将隐藏：鼠标点击发送后，把焦点交给输入框。
  const focusWasOnSend = value && document.activeElement === els.send;

  state.streaming = value;
  if (value) {
    state.streamStartedAt = performance.now();
  }
  els.send.hidden = value;
  els.stop.hidden = !value;
  els.resetChat.disabled = value || !state.sessionId;
  els.newChat.disabled = value;
  els.reasoning.disabled = value;
  els.compactChat.disabled = value;
  els.input.placeholder = value ? STREAMING_PLACEHOLDER : IDLE_PLACEHOLDER;
  document.body.classList.toggle("is-streaming", value);
  // 流式增量会高频改动 text 节点；期间关闭 live 播报，结束时再一次性播报。
  els.messages.setAttribute("aria-live", value ? "off" : "polite");

  if (value) {
    disarmReset();
  }
  if (focusWasOnStop) {
    els.input.focus();
  }
  if (focusWasOnSend) {
    els.input.focus();
  }
}

/* 重置上下文不可撤销：第一次点击只进入确认状态，第二次点击才执行。 */
export function armReset() {
  window.clearTimeout(resetTimer);
  els.resetChat.classList.add("is-armed");
  els.resetChat.querySelector("span").textContent = RESET_CONFIRM_LABEL;
  els.resetChat.setAttribute("aria-label", RESET_CONFIRM_LABEL);
  resetTimer = window.setTimeout(disarmReset, RESET_CONFIRM_MS);
}

export function disarmReset() {
  window.clearTimeout(resetTimer);
  resetTimer = 0;
  els.resetChat.classList.remove("is-armed");
  els.resetChat.querySelector("span").textContent = RESET_LABEL;
  els.resetChat.setAttribute("aria-label", RESET_LABEL);
}

export function isResetArmed() {
  return els.resetChat.classList.contains("is-armed");
}

export function setStatus(kind, text) {
  els.statusDot.className = `status-dot ${kind}`;
  els.statusText.textContent = text;
}

export function markConnectionError(error) {
  if (error instanceof TypeError) {
    setStatus("offline", "无法连接本地接口");
  } else {
    setStatus("online", "接口返回错误");
  }
}

/* 向屏幕阅读器一次性播报（用于流式结束后补发最终内容）。 */
export function announce(text) {
  if (!els.srStatus) {
    return;
  }
  const message = String(text ?? "").trim();
  if (!message) {
    return;
  }
  // 先清空再写入，确保重复的文案也会被重新朗读。
  els.srStatus.textContent = "";
  window.requestAnimationFrame(() => {
    els.srStatus.textContent = message;
  });
}
