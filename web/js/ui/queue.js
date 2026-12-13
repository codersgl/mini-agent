/* 排队消息：生成期间回车提交的消息先存着，本轮结束后再发。 */

import { els } from "../core/dom.js";
import { state } from "../core/state.js";
import { autoResize } from "./composer.js";
import { announce } from "./status.js";

export function queueMessage(text) {
  state.queued = text;
  els.queueText.textContent = text;
  els.queue.hidden = false;
  announce("已排队，本轮结束后发送");
}

export function clearQueue() {
  state.queued = null;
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
