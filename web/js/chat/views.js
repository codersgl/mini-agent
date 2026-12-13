/* 每个会话各自的消息容器。
 *
 * 关键点：切换会话时只切换 `#messages` 里挂哪个 `.session-view`，而不是清空
 * 重建。这样正在后台生成的会话，其 DOM 会继续在原地更新、被保留在内存里，切回
 * 去时能直接看到完整内容，也不影响别的会话。
 */

import { els } from "../core/dom.js";

const views = new Map(); // sessionId -> HTMLElement(.session-view)
const scrollTops = new Map(); // sessionId -> 上次滚动位置
let currentId = null;

export function getView(sessionId) {
  let view = views.get(sessionId);
  if (!view) {
    view = document.createElement("div");
    view.className = "session-view";
    view.dataset.sessionId = sessionId;
    views.set(sessionId, view);
  }
  return view;
}

export function currentView() {
  return currentId ? (views.get(currentId) ?? null) : null;
}

export function currentViewId() {
  return currentId;
}

/* 让某个会话的容器成为唯一可见内容，并恢复它的滚动位置。 */
export function showView(sessionId) {
  if (currentId && currentId !== sessionId) {
    scrollTops.set(currentId, els.messages.scrollTop);
  }
  const view = getView(sessionId);
  if (els.messages.firstChild !== view) {
    els.messages.replaceChildren(view);
  }
  currentId = sessionId;
  // 新视图默认贴底；恢复过的视图回到上次位置。
  els.messages.scrollTop =
    scrollTops.get(sessionId) ?? els.messages.scrollHeight;
  return view;
}

export function removeView(sessionId) {
  const view = views.get(sessionId);
  if (view) {
    view.remove();
    views.delete(sessionId);
  }
  scrollTops.delete(sessionId);
  if (currentId === sessionId) {
    currentId = null;
  }
}
