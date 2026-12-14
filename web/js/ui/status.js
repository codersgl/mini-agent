/* 连接状态与生成状态的界面反馈。 */

import { STREAMING_PLACEHOLDER, READONLY_PLACEHOLDER } from "../core/config.js";
import { els } from "../core/dom.js";
import { state } from "../core/state.js";
import { computeViewState } from "../core/viewState.js";

const IDLE_PLACEHOLDER = els.input.placeholder;

/* 开始为某个会话生成：记录全局单流状态并刷新输入区。 */
export function beginStreaming(sessionId) {
  state.streamSessionId = sessionId;
  state.streaming = true;
  state.streamStartedAt = performance.now();
  refreshStreamingUi();
}

/* 生成结束：清除全局单流状态并刷新输入区。 */
export function endStreaming() {
  state.streamSessionId = null;
  state.streaming = false;
  state.abortController = null;
  refreshStreamingUi();
}

/* 根据当前状态与正在查看的会话刷新输入区、停止按钮与占位文案。 */
export function refreshStreamingUi() {
  const view = computeViewState({
    streaming: state.streaming,
    streamSessionId: state.streamSessionId,
    activeSessionId: state.sessionId,
  });

  const sendHadFocus = document.activeElement === els.send;
  const stopHadFocus = document.activeElement === els.stop;

  els.send.hidden = view.showStop;
  els.stop.hidden = !view.showStop;
  els.send.disabled = view.disableComposer;
  els.input.disabled = view.disableComposer;
  els.newChat.disabled = view.disableManagement;
  els.reasoning.disabled = view.disableManagement;
  els.compactChat.disabled = view.disableManagement;
  if (els.openSettings) {
    els.openSettings.disabled = view.disableManagement;
  }
  els.input.placeholder = view.viewingStream
    ? STREAMING_PLACEHOLDER
    : view.readOnly
      ? READONLY_PLACEHOLDER
      : IDLE_PLACEHOLDER;
  // 仅当正在查看生成中的会话时才关闭 live 播报。
  document.body.classList.toggle("is-viewing-stream", view.viewingStream);
  els.messages.setAttribute("aria-live", view.viewingStream ? "off" : "polite");

  // 按钮因状态切换而隐藏时，别让焦点掉到 <body>。
  if ((sendHadFocus && els.send.hidden) || (stopHadFocus && els.stop.hidden)) {
    els.input.focus();
  }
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
