/* 消息区的滚动辅助。 */

import { els } from "../core/dom.js";

export function isNearBottom() {
  const element = els.messages;
  return element.scrollHeight - element.scrollTop - element.clientHeight < 160;
}

export function scrollToBottom() {
  els.messages.scrollTop = els.messages.scrollHeight;
}
