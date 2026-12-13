/* 输入框尺寸、焦点与快捷提示词。 */

import { els } from "../core/dom.js";
import { closeSidebar } from "./sidebar.js";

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
  autoResize();
  closeSidebar();
  els.input.focus();
}
