/* 每个会话各自的消息容器。
 *
 * 关键点：切换会话时只切换 `#messages` 里挂哪个 `.session-view`，而不是清空
 * 重建。这样正在后台生成的会话，其 DOM 会继续在原地更新、被保留在内存里，切回
 * 去时能直接看到完整内容，也不影响别的会话。
 */

import { els } from "../core/dom.js";
import { state } from "../core/state.js";

const views = new Map(); // sessionId -> HTMLElement(.session-view)（Map 的插入顺序即 LRU 顺序）
const scrollTops = new Map(); // sessionId -> 上次滚动位置
let currentId = null;

/* 非当前、非生成中的会话视图最多缓存这么多个：长期使用时不至于把每个打开过的
 * 会话的整棵 DOM 都永久留在内存里。正在生成的视图不能回收，切回即用。 */
const MAX_CACHED_VIEWS = 8;

function touch(sessionId, view) {
  views.delete(sessionId);
  views.set(sessionId, view);
}

export function getView(sessionId) {
  let view = views.get(sessionId);
  if (!view) {
    view = document.createElement("div");
    view.className = "session-view";
    view.dataset.sessionId = sessionId;
    views.set(sessionId, view);
  } else {
    touch(sessionId, view);
  }
  return view;
}

/* 淘汰最久未用的会话视图：不碰当前会话与正在后台生成的会话。 */
function trimViewCache() {
  if (views.size <= MAX_CACHED_VIEWS) {
    return;
  }
  for (const id of [...views.keys()]) {
    if (views.size <= MAX_CACHED_VIEWS) {
      break;
    }
    if (id === currentId || state.streams.has(id)) {
      continue;
    }
    views.get(id)?.remove();
    views.delete(id);
    scrollTops.delete(id);
  }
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
  trimViewCache();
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
