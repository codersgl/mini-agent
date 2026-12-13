/* 会话生命周期：恢复、创建、切换、重置与侧栏历史列表。 */

import { api } from "../core/api.js";
import { STORAGE_KEYS } from "../core/config.js";
import { els } from "../core/dom.js";
import { state } from "../core/state.js";
import { readStorage, removeStorage, writeStorage } from "../core/storage.js";
import { focusInput } from "../ui/composer.js";
import { refreshContextUsage } from "../ui/context.js";
import { syncReasoning } from "../ui/reasoning.js";
import { closeSidebar } from "../ui/sidebar.js";
import {
  markConnectionError,
  setStatus,
} from "../ui/status.js";
import { setChatTitle } from "../ui/title.js";
import { toast } from "../ui/toast.js";
import { renderHistory } from "./history.js";
import { appendErrorBlock, clearMessages } from "./messages.js";

export async function bootstrapSession() {
  const stored = readStorage(STORAGE_KEYS.session);
  if (stored) {
    state.sessionId = stored;
    setSessionLabel(stored);
    setStatus("connecting", "恢复会话");

    try {
      const response = await api(`/sessions/${encodeURIComponent(stored)}/messages`);
      renderHistory(await response.json());
      await syncReasoning();
      await refreshContextUsage();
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

export async function createNewSession({ greeting = true } = {}) {
  const response = await api("/sessions", { method: "POST" });
  const data = await response.json();
  if (!data || !data.session_id) {
    throw new Error("服务端没有返回 session_id");
  }

  state.sessionId = data.session_id;
  writeStorage(STORAGE_KEYS.session, state.sessionId);
  setSessionLabel(state.sessionId);
  clearMessages({ welcome: true });
  setStatus("online", "本地接口在线");

  await syncReasoning();
  await refreshContextUsage();

  if (greeting) {
    toast("已开始新对话");
  }
  focusInput();
  await refreshSessionList();
}

export async function newChat() {
  if (state.streaming) {
    return;
  }

  closeSidebar();
  try {
    await createNewSession();
  } catch (error) {
    markConnectionError(error);
    toast(`创建会话失败：${error.message}`, "error");
  }
}

/* 切换到某个历史会话：加载其历史、设置与用量，并更新标题。 */
export async function openSession(sessionId) {
  if (!sessionId) {
    return;
  }
  closeSidebar();
  if (sessionId === state.sessionId || state.streaming) {
    return;
  }

  state.sessionId = sessionId;
  writeStorage(STORAGE_KEYS.session, sessionId);
  setSessionLabel(sessionId);
  setStatus("connecting", "加载会话");

  try {
    const response = await api(
      `/sessions/${encodeURIComponent(sessionId)}/messages`,
    );
    renderHistory(await response.json());
    await syncReasoning();
    await refreshContextUsage();
    await applyServerTitle(sessionId);
    setStatus("online", "本地接口在线");
    focusInput();
  } catch (error) {
    markConnectionError(error);
    toast(`无法加载会话：${error.message}`, "error");
  }
  await refreshSessionList();
}

export async function resetSession() {
  if (!state.sessionId || state.streaming) {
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
    els.resetChat.disabled = true;
    return;
  }

  els.sessionId.textContent =
    sessionId.length > 10 ? `${sessionId.slice(0, 8)}…` : sessionId;
  els.sessionId.title = sessionId;
  els.copySession.disabled = false;
  els.resetChat.disabled = state.streaming;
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
    if (data && data.title) {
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

function renderSessionList(sessions) {
  const list = els.sessionList;
  if (!list) {
    return;
  }
  closeSessionMenu();
  list.replaceChildren();
  if (!Array.isArray(sessions) || sessions.length === 0) {
    return;
  }

  for (const item of sessions) {
    if (!item || !item.session_id) {
      continue;
    }
    list.append(buildSessionRow(item));
  }
}

/* 单个会话行：标题按钮 + 「更多」操作菜单（重命名 / 重新生成 / 删除）。 */
function buildSessionRow(item) {
  const isActive = item.session_id === state.sessionId;

  const row = document.createElement("div");
  row.className = "session-row-item";
  row.dataset.sessionId = item.session_id;
  if (isActive) {
    row.classList.add("active");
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
  more.disabled = state.streaming;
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
  if (!sessionId || state.streaming) {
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

