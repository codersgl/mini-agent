/* 会话生命周期：恢复、创建、切换、重置与侧栏历史列表。 */

import { api } from "../core/api.js";
import { STORAGE_KEYS } from "../core/config.js";
import { els } from "../core/dom.js";
import { state, isStreaming, streamingSessionIds } from "../core/state.js";
import { readStorage, removeStorage, writeStorage } from "../core/storage.js";
import { clearPending } from "../ui/attachments.js";
import { focusInput, hasDraft, restoreDraft, saveDraft } from "../ui/composer.js";
import { refreshContextUsage, showContextFor } from "../ui/context.js";
import { refundQueueToSession } from "../ui/queue.js";
import { showStoredReasoning, syncReasoning } from "../ui/reasoning.js";
import { closeSettings, syncModel } from "../ui/settings.js";
import { closeSidebar } from "../ui/sidebar.js";
import {
  markConnectionError,
  refreshStreamingUi,
  setStatus,
} from "../ui/status.js";
import { setChatTitle } from "../ui/title.js";
import { toast } from "../ui/toast.js";
import { renderHistory } from "./history.js";
import { appendErrorBlock, clearMessages } from "./messages.js";
import { removeView, showView } from "./views.js";

export async function bootstrapSession() {
  const stored = readStorage(STORAGE_KEYS.session);
  if (stored) {
    state.sessionId = stored;
    setSessionLabel(stored);
    showView(stored);
    refreshStreamingUi();
    setStatus("connecting", "恢复会话");

    try {
      const response = await api(`/sessions/${encodeURIComponent(stored)}/messages`);
      renderHistory(await response.json());
      await syncReasoning();
      await syncModel();
      await refreshContextUsage(stored);
      await applyServerTitle(stored);
      setStatus("online", "本地接口在线");
    } catch (error) {
      markConnectionError(error);
      appendErrorBlock(`无法恢复会话：${error.message}`);
    }
    await refreshSessionList();
    return;
  }

  try {
    await createNewSession({ greeting: false });
  } catch (error) {
    markConnectionError(error);
    appendErrorBlock(`无法创建会话：${error.message}`);
  }
}

export async function createNewSession({ greeting = true, replaces = null } = {}) {
  closeSettings();
  const path = replaces
    ? `/sessions?replaces=${encodeURIComponent(replaces)}`
    : "/sessions";
  const response = await api(path, { method: "POST" });
  const data = await response.json();
  if (!data || !data.session_id) {
    throw new Error("服务端没有返回 session_id");
  }

  state.sessionId = data.session_id;
  writeStorage(STORAGE_KEYS.session, state.sessionId);
  setSessionLabel(state.sessionId);
  showView(state.sessionId);
  refreshStreamingUi();
  clearMessages({ welcome: true });
  restoreDraft(state.sessionId);
  clearPending();
  setStatus("online", "本地接口在线");

  // 被替换掉的空会话（若后端确实删除了）清掉它的缓存视图即可。
  if (replaces && replaces !== state.sessionId) {
    removeView(replaces);
  }

  await syncReasoning();
  await syncModel();
  await refreshContextUsage();

  if (greeting) {
    toast("已开始新对话");
  }
  focusInput();
  await refreshSessionList();
}

export async function newChat() {
  closeSidebar();
  const previous = state.sessionId;
  saveDraft(previous);
  // 离开时把该会话排队的消息退回它的草稿，避免丢失或误发到新会话。
  refundQueueToSession(previous);
  // 上一个会话若是“空会话”（无消息、无草稿、且不在生成），新建时顺带清掉，
  // 避免堆积多条“未命名对话”；是否真的为空由后端判定（有非 system 消息就保留）。
  const replaces =
    previous && !hasDraft(previous) && !isStreaming(previous) ? previous : null;
  try {
    await createNewSession({ replaces });
  } catch (error) {
    markConnectionError(error);
    toast(`创建会话失败：${error.message}`, "error");
  }
}

/* 切换到某个历史会话。
 *
 * 生成期间也允许切换：后台的生成流绑定在它自己的会话与容器上，切走不会中断，
 * 切回可直接看到最新内容。查看正在生成的会话时输入框可用（可排队）；查看其它
 * 会话时可直接发送，开启一条新的并行生成（跨会话并行）。
 */
export async function openSession(sessionId) {
  closeSettings();
  if (!sessionId || sessionId === state.sessionId) {
    return;
  }
  closeSidebar();

  const previous = state.sessionId;
  saveDraft(previous);
  // 切换会话时清空待发送图片，避免把为上个会话准备的图片误发到当前会话。
  clearPending();
  // 离开时把该会话排队的消息退回它的草稿，避免发到别的会话。
  refundQueueToSession(previous);

  state.sessionId = sessionId;
  writeStorage(STORAGE_KEYS.session, sessionId);
  setSessionLabel(sessionId);
  const view = showView(sessionId);
  refreshStreamingUi();

  const streamingHere = isStreaming(sessionId);
  if (streamingHere) {
    // 正在生成：直接显示它现有的 DOM，不重新拉取历史（避免清掉进行中的内容）。
    // 先用视图里的首条用户消息回退标题，随后若有服务端标题再覆盖。
    const firstUser = view.querySelector(".message.user .bubble");
    setChatTitle(firstUser ? firstUser.textContent : "");
    restoreDraft(sessionId);
    showStoredReasoning();
    showContextFor(sessionId);
    await applyServerTitle(sessionId);
    setStatus("online", "本地接口在线");
    focusInput();
    await refreshSessionList();
    return;
  }

  setStatus("connecting", "加载会话");
  try {
    const response = await api(
      `/sessions/${encodeURIComponent(sessionId)}/messages`,
    );
    const messages = await response.json();
    // 加载期间可能又切到了别的会话：以最新选择为准，不要覆盖。
    if (state.sessionId !== sessionId) {
      return;
    }
    renderHistory(messages);
    restoreDraft(sessionId);
    await syncReasoning();
    await syncModel();
    await refreshContextUsage(sessionId);
    await applyServerTitle(sessionId);
    if (state.sessionId === sessionId) {
      setStatus("online", "本地接口在线");
      focusInput();
    }
  } catch (error) {
    markConnectionError(error);
    toast(`无法加载会话：${error.message}`, "error");
  }
  await refreshSessionList();
}

export async function resetSession() {
  if (!state.sessionId || isStreaming(state.sessionId)) {
    return;
  }

  try {
    await api(`/sessions/${encodeURIComponent(state.sessionId)}/reset`, {
      method: "POST",
    });
    clearMessages({ welcome: true });
    await refreshContextUsage();
    toast("上下文已清空");
    focusInput();
  } catch (error) {
    markConnectionError(error);
    toast(`重置失败：${error.message}`, "error");
  }
}

export function setSessionLabel(sessionId) {
  if (!sessionId) {
    els.sessionId.textContent = "—";
    els.sessionId.removeAttribute("title");
    els.copySession.disabled = true;
    return;
  }

  els.sessionId.textContent =
    sessionId.length > 10 ? `${sessionId.slice(0, 8)}…` : sessionId;
  els.sessionId.title = sessionId;
  els.copySession.disabled = false;
}

/* 用服务端生成的标题更新顶栏与页面标题。 */
export function applyTitle(title) {
  const flat = String(title ?? "").trim();
  if (flat) {
    setChatTitle(flat);
  }
}

/* 拉取指定会话的标题并用于顶栏；失败时静默回退到首条消息标题。 */
export async function applyServerTitle(sessionId) {
  if (!sessionId) {
    return;
  }
  try {
    const response = await api(`/sessions/${encodeURIComponent(sessionId)}`);
    const data = await response.json();
    // 仅在仍停留在该会话时更新顶栏，避免异步返回时覆盖别的会话标题。
    if (data && data.title && sessionId === state.sessionId) {
      applyTitle(data.title);
    }
  } catch (error) {
    console.debug("无法获取会话标题", error);
  }
}

/* 侧栏历史列表：拉取所有会话并按最近更新时间渲染。 */
export async function refreshSessionList() {
  if (!els.sessionList) {
    return null;
  }
  try {
    const response = await api("/sessions");
    const sessions = await response.json();
    renderSessionList(sessions);
    return sessions;
  } catch (error) {
    console.debug("无法获取会话列表", error);
    return null;
  }
}

/* 去抖版刷新：用于流式过程中高频触发的场景（done / title / finally）。
 * 合并短时间内的多次调用，避免反复全量拉取并重建侧栏 DOM。 */
let scheduledRefreshTimer = 0;

export function scheduleRefreshSessionList(delay = 120) {
  if (scheduledRefreshTimer) {
    return;
  }
  scheduledRefreshTimer = window.setTimeout(() => {
    scheduledRefreshTimer = 0;
    refreshSessionList();
  }, delay);
}

function renderSessionList(sessions) {
  const list = els.sessionList;
  if (!list) {
    return;
  }
  closeSessionMenu();
  list.replaceChildren();

  const serverList = Array.isArray(sessions)
    ? sessions.filter((item) => item && item.session_id)
    : [];
  const serverIds = new Set(serverList.map((item) => item.session_id));

  // 兜底：当前会话 / 正在生成的会话若服务端暂时没列出（例如刚落盘的空会话），
  // 本地也补一行，避免切换后“凭空消失”。
  const extras = [];
  const candidates = [...streamingSessionIds(), state.sessionId];
  for (const id of candidates) {
    if (id && !serverIds.has(id) && !extras.some((item) => item.session_id === id)) {
      extras.push({ session_id: id, title: null, updated_at: null });
    }
  }

  const merged = [...extras, ...serverList];
  if (merged.length === 0) {
    return;
  }

  for (const item of merged) {
    list.append(buildSessionRow(item));
  }
}

/* 单个会话行：标题按钮 + 「更多」操作菜单（重命名 / 重新生成 / 删除）。 */
function buildSessionRow(item) {
  const isActive = item.session_id === state.sessionId;
  const isGenerating = isStreaming(item.session_id);

  const row = document.createElement("div");
  row.className = "session-row-item";
  row.dataset.sessionId = item.session_id;
  if (isActive) {
    row.classList.add("active");
  }
  if (isGenerating) {
    row.classList.add("is-generating");
  }

  const button = document.createElement("button");
  button.type = "button";
  button.className = "session-item";
  button.dataset.sessionId = item.session_id;
  if (isActive) {
    button.classList.add("active");
    button.setAttribute("aria-current", "true");
  }

  const title = document.createElement("span");
  title.className = "session-item-title";
  title.textContent = (item.title || "").trim() || "未命名对话";

  button.append(title);
  button.title = item.title || item.session_id;
  button.addEventListener("click", () => openSession(item.session_id));

  const more = document.createElement("button");
  more.type = "button";
  more.className = "session-more";
  more.setAttribute("aria-label", "会话操作");
  more.setAttribute("aria-haspopup", "menu");
  more.setAttribute("aria-expanded", "false");
  more.title = "会话操作";
  more.textContent = "⋯";
  more.disabled = isStreaming(item.session_id);
  more.addEventListener("click", (event) => {
    event.stopPropagation();
    toggleSessionMenu(row);
  });

  row.append(button, more, buildSessionMenu(item, row));
  return row;
}

function buildSessionMenu(item, row) {
  const menu = document.createElement("div");
  menu.className = "session-menu";
  menu.setAttribute("role", "menu");
  menu.hidden = true;

  const rename = sessionMenuItem("重命名");
  rename.addEventListener("click", (event) => {
    event.stopPropagation();
    closeSessionMenu();
    beginRename(item, row);
  });

  const regen = sessionMenuItem("重新生成标题");
  regen.addEventListener("click", (event) => {
    event.stopPropagation();
    closeSessionMenu();
    regenerateSessionTitle(item.session_id);
  });

  const remove = sessionMenuItem("删除", "danger");
  remove.addEventListener("click", (event) => {
    event.stopPropagation();
    closeSessionMenu();
    deleteSession(item.session_id);
  });

  menu.append(rename, regen, remove);
  return menu;
}

function sessionMenuItem(label, kind) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "session-menu-item";
  if (kind) {
    button.classList.add(kind);
  }
  button.setAttribute("role", "menuitem");
  button.textContent = label;
  return button;
}

/* 同一时刻只允许一个菜单展开；用行内 input 完成重命名。 */
let activeMenuRow = null;

export function closeSessionMenu() {
  if (!activeMenuRow) {
    return;
  }
  const menu = activeMenuRow.querySelector(".session-menu");
  const more = activeMenuRow.querySelector(".session-more");
  if (menu) {
    menu.hidden = true;
  }
  if (more) {
    more.setAttribute("aria-expanded", "false");
  }
  activeMenuRow.classList.remove("menu-open");
  activeMenuRow = null;
}

function toggleSessionMenu(row) {
  if (activeMenuRow === row) {
    closeSessionMenu();
    return;
  }
  closeSessionMenu();
  const menu = row.querySelector(".session-menu");
  const more = row.querySelector(".session-more");
  if (!menu) {
    return;
  }
  menu.hidden = false;
  if (more) {
    more.setAttribute("aria-expanded", "true");
  }
  row.classList.add("menu-open");
  activeMenuRow = row;
}

function beginRename(item, row) {
  const button = row.querySelector(".session-item");
  const more = row.querySelector(".session-more");
  if (!button || !more) {
    return;
  }

  const input = document.createElement("input");
  input.type = "text";
  input.className = "session-rename-input";
  input.value = (item.title || "").trim();
  input.maxLength = 80;
  input.setAttribute("aria-label", "会话标题");
  input.placeholder = "会话标题";

  button.hidden = true;
  more.hidden = true;
  row.append(input);
  input.focus();
  input.select();

  let settled = false;
  const finish = async (commit) => {
    if (settled) {
      return;
    }
    settled = true;
    const value = input.value.trim();
    input.remove();
    button.hidden = false;
    more.hidden = false;
    if (commit && value && value !== (item.title || "").trim()) {
      const ok = await renameSession(item.session_id, value);
      if (!ok) {
        await refreshSessionList();
      }
    } else {
      await refreshSessionList();
    }
  };

  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      finish(true);
    } else if (event.key === "Escape") {
      event.preventDefault();
      finish(false);
    }
  });
  input.addEventListener("blur", () => finish(true));
}

/* 手动重命名会话；成功后刷新列表与（若为当前会话）顶栏标题。 */
export async function renameSession(sessionId, title) {
  const trimmed = String(title ?? "").trim();
  if (!sessionId || !trimmed) {
    return false;
  }
  try {
    const response = await api(`/sessions/${encodeURIComponent(sessionId)}/title`, {
      method: "PUT",
      body: JSON.stringify({ title: trimmed }),
    });
    const data = await response.json();
    if (sessionId === state.sessionId) {
      applyTitle(data.title);
    }
    toast("已重命名");
    await refreshSessionList();
    return true;
  } catch (error) {
    markConnectionError(error);
    toast(`重命名失败：${error.message}`, "error");
    return false;
  }
}

/* 根据首条用户消息重新生成标题。 */
export async function regenerateSessionTitle(sessionId) {
  if (!sessionId) {
    return;
  }
  try {
    const response = await api(`/sessions/${encodeURIComponent(sessionId)}/title`, {
      method: "POST",
    });
    const data = await response.json();
    if (sessionId === state.sessionId) {
      applyTitle(data.title);
    }
    toast("已重新生成标题");
    await refreshSessionList();
  } catch (error) {
    markConnectionError(error);
    toast(`重新生成失败：${error.message}`, "error");
  }
}

/* 删除会话；若删的是当前会话，则新建一个空会话避免界面停在已删除会话上。 */
export async function deleteSession(sessionId) {
  if (!sessionId || isStreaming(sessionId)) {
    return;
  }
  const wasActive = sessionId === state.sessionId;
  try {
    await api(`/sessions/${encodeURIComponent(sessionId)}`, { method: "DELETE" });
  } catch (error) {
    markConnectionError(error);
    toast(`删除失败：${error.message}`, "error");
    return;
  }

  removeView(sessionId);

  if (!wasActive) {
    toast("已删除会话");
    await refreshSessionList();
    return;
  }

  state.sessionId = null;
  removeStorage(STORAGE_KEYS.session);
  try {
    await createNewSession({ greeting: false });
    toast("已删除会话");
  } catch (error) {
    markConnectionError(error);
    toast(`创建会话失败：${error.message}`, "error");
    await refreshSessionList();
  }
}

/* 点击别处或按 Esc 时收起已展开的会话菜单。 */
document.addEventListener("click", (event) => {
  if (activeMenuRow && !activeMenuRow.contains(event.target)) {
    closeSessionMenu();
  }
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    closeSessionMenu();
  }
});
