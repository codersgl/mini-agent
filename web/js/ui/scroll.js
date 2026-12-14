/* 消息区的滚动辅助。
 *
 * 流式期间每个增量都会触发“跟随到底部”。若每次都读 scrollHeight + 写 scrollTop，
 * 会在高频 token 下造成强制同步布局（layout thrash），是卡顿的重要来源。这里改为：
 * 用一个 pinned 标志记录“是否贴底”（由滚动事件维护），followScroll 只在贴底时用
 * requestAnimationFrame 合并、一帧最多滚动一次，绝不在每个 delta 上读布局。
 */

import { els } from "../core/dom.js";

const NEAR_BOTTOM_PX = 160;

/* 视图当前是否贴底（跟随新内容）。初始为 true，滚动时更新。 */
let pinned = true;
/* 是否已经安排了一次 rAF 滚动，用于合并同帧内的多次调用。 */
let scrollScheduled = false;

export function isNearBottom() {
  const element = els.messages;
  return (
    element.scrollHeight - element.scrollTop - element.clientHeight <
    NEAR_BOTTOM_PX
  );
}

export function scrollToBottom() {
  pinned = true;
  els.messages.scrollTop = els.messages.scrollHeight;
}

/* 追加内容后调用：贴底时跟随到底部。
 * 不读布局：是否贴底由 pinned（滚动事件维护）决定；滚动合并到下一帧执行。 */
export function followScroll() {
  if (!pinned || scrollScheduled) {
    return;
  }
  scrollScheduled = true;
  window.requestAnimationFrame(() => {
    scrollScheduled = false;
    if (pinned) {
      els.messages.scrollTop = els.messages.scrollHeight;
    }
  });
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
        // 用户滚动后更新“是否贴底”，并据此显示/隐藏“跳到最新”。
        pinned = isNearBottom();
        syncJumpButton();
      });
    },
    { passive: true },
  );

  els.jumpBottom.addEventListener("click", () => {
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    pinned = true;
    els.messages.scrollTo({
      top: els.messages.scrollHeight,
      behavior: reduced ? "auto" : "smooth",
    });
  });
}
