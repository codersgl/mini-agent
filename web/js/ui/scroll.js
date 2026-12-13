/* 消息区的滚动辅助。 */

import { els } from "../core/dom.js";

const NEAR_BOTTOM_PX = 160;

export function isNearBottom() {
  const element = els.messages;
  return (
    element.scrollHeight - element.scrollTop - element.clientHeight <
    NEAR_BOTTOM_PX
  );
}

export function scrollToBottom() {
  els.messages.scrollTop = els.messages.scrollHeight;
}

/* 追加内容后调用：贴底时跟到底，否则让「跳到最新」按钮出现。 */
export function followScroll(wasNearBottom) {
  if (wasNearBottom) {
    scrollToBottom();
  } else {
    syncJumpButton();
  }
}

export function syncJumpButton() {
  const wasFocused = document.activeElement === els.jumpBottom;
  els.jumpBottom.hidden = isNearBottom();
  // 按钮隐藏时焦点不能掉到 <body>，交给输入框。
  if (wasFocused && els.jumpBottom.hidden) {
    els.input.focus();
  }
}

export function bindJumpButton() {
  let ticking = false;
  els.messages.addEventListener(
    "scroll",
    () => {
      if (ticking) {
        return;
      }
      ticking = true;
      window.requestAnimationFrame(() => {
        ticking = false;
        syncJumpButton();
      });
    },
    { passive: true },
  );

  els.jumpBottom.addEventListener("click", () => {
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    els.messages.scrollTo({
      top: els.messages.scrollHeight,
      behavior: reduced ? "auto" : "smooth",
    });
  });
}
