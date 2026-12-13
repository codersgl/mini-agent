/* 连接状态与生成状态的界面反馈。 */

import { DEFAULT_HINT } from "../core/config.js";
import { els } from "../core/dom.js";
import { state } from "../core/state.js";

export function setStreaming(value) {
  state.streaming = value;
  els.send.disabled = value;
  els.send.hidden = value;
  els.stop.hidden = !value;
  els.send.classList.toggle("is-busy", value);
  els.send.setAttribute("aria-label", value ? "正在生成回复" : "发送消息");
  els.resetChat.disabled = value || !state.sessionId;
  els.newChat.disabled = value;
  els.composerHint.textContent = value
    ? "Agent 正在执行，点击停止可中断"
    : DEFAULT_HINT;
  document.body.classList.toggle("is-streaming", value);
  // 流式增量会高频改动 text 节点；期间关闭 live 播报，结束时再一次性播报。
  els.messages.setAttribute("aria-live", value ? "off" : "polite");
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
