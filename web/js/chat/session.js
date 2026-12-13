/* 会话生命周期：恢复、创建、重置与侧栏标签。 */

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
      setStatus("online", "本地接口在线");
    } catch (error) {
      markConnectionError(error);
      appendErrorBlock(`无法恢复会话：${error.message}`);
    }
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
