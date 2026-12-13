/* 排队消息：生成期间回车提交的消息先存着，本轮结束后再发。
 *
 * 队列绑定到具体会话（queuedSessionId）。离开会话时把未发送的排队内容退回该会话
 * 的草稿，避免把消息误发到别的会话。
 */

import { els } from "../core/dom.js";
import { state } from "../core/state.js";
import { appendDraft, autoResize } from "./composer.js";
import { announce } from "./status.js";

export function queueMessage(text) {
  state.queued = text;
  state.queuedSessionId = state.sessionId;
  els.queueText.textContent = text;
  els.queue.hidden = false;
  announce("已排队，本轮结束后发送");
}

export function clearQueue() {
  state.queued = null;
  state.queuedSessionId = null;
  els.queueText.textContent = "";
  els.queue.hidden = true;
}

/* 取消排队：把消息放回输入框，由用户决定何时发送。 */
export function cancelQueue() {
  const text = state.queued;
  clearQueue();
  if (!text) {
    return;
  }
  const draft = els.input.value;
  els.input.value = draft ? `${text}\n${draft}` : text;
  autoResize();
  els.input.focus();
  announce("已取消排队，消息已放回输入框");
}

/* 离开某会话时，把它排队的消息退回它的草稿。 */
export function refundQueueToSession(sessionId) {
  if (!state.queued || state.queuedSessionId !== sessionId) {
    return;
  }
  const text = state.queued;
  clearQueue();
  appendDraft(sessionId, text);
}
