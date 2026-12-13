/* 对话标题：取首条用户消息，同时写入页面标题。 */

import { els } from "../core/dom.js";
import { clipText } from "../core/utils.js";

const DEFAULT_TITLE = "新对话";
const MAX_TITLE_LENGTH = 36;

let isDefault = true;

export function setChatTitle(text) {
  const flat = String(text ?? "").replace(/\s+/g, " ").trim();
  const title = flat ? clipText(flat, MAX_TITLE_LENGTH) : DEFAULT_TITLE;
  isDefault = !flat;
  els.chatTitle.textContent = title;
  els.chatTitle.title = flat;
  document.title = isDefault ? "mini-agent" : `${title} · mini-agent`;
}

/* 还没有用户消息时为 true；此时第一条消息会成为标题。 */
export function titleIsDefault() {
  return isDefault;
}
