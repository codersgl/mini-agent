/* 会话生命周期：恢复、创建、切换、重置与侧栏历史列表。 */

import { api } from "../core/api.js";
import { STORAGE_KEYS } from "../core/config.js";
import { els } from "../core/dom.js";
import { state } from "../core/state.js";
import { readStorage, writeStorage } from "../core/storage.js";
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
  list.replaceChildren();
  if (!Array.isArray(sessions) || sessions.length === 0) {
    return;
  }

  for (const item of sessions) {
    if (!item || !item.session_id) {
      continue;
    }
    const button = document.createElement("button");
    button.type = "button";
    button.className = "session-item";
    button.dataset.sessionId = item.session_id;
    if (item.session_id === state.sessionId) {
      button.classList.add("active");
      button.setAttribute("aria-current", "true");
    }

    const title = document.createElement("span");
    title.className = "session-item-title";
    title.textContent = (item.title || "").trim() || "未命名对话";

    button.append(title);
    button.title = item.title || item.session_id;
    button.addEventListener("click", () => openSession(item.session_id));
    list.append(button);
  }
}
