/* 会话生命周期：恢复、创建、切换、重置与侧栏历史列表。 */

import { api } from "../core/api.js";
import { STORAGE_KEYS } from "../core/config.js";
import { els } from "../core/dom.js";
import { filterSessionsByQuery } from "../core/sessionSearch.js";
import { state, isStreaming, streamingSessionIds } from "../core/state.js";
import { readStorage, removeStorage, writeStorage } from "../core/storage.js";
import { shortenPath } from "../core/utils.js";
import { clearPending } from "../ui/attachments.js";
import { focusInput, hasDraft, restoreDraft, saveDraft } from "../ui/composer.js";
import { refreshContextUsage, showContextFor } from "../ui/context.js";
import { confirmModal, formModal } from "../ui/modal.js";
import { workspaceFormModal } from "../ui/directoryPicker.js";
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
  // 先拉取工作区列表：侧栏按工作区分组、新建会话都要用到。
  try {
    await loadWorkspaces();
  } catch (error) {
    console.debug("无法获取工作区列表", error);
  }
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

export async function createNewSession({
  greeting = true,
  replaces = null,
  workspaceId = state.workspaceId,
} = {}) {
  closeSettings();
  if (!workspaceId) {
    await loadWorkspaces();
    workspaceId = state.workspaceId;
  }
  const params = new URLSearchParams();
  if (replaces) {
    params.set("replaces", replaces);
  }
  if (workspaceId) {
    params.set("workspace_id", workspaceId);
  }
  const query = params.toString();
  const path = query ? `/sessions?${query}` : "/sessions";
  const response = await api(path, { method: "POST" });
  const data = await response.json();
  if (!data || !data.session_id) {
    throw new Error("服务端没有返回 session_id");
  }

  state.sessionId = data.session_id;
  if (data.workspace_id) {
    state.workspaceId = data.workspace_id;
    writeStorage(STORAGE_KEYS.workspace, data.workspace_id);
  }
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
export async function openSession(sessionId, { force = false } = {}) {
  closeSettings();
  if (!sessionId || (sessionId === state.sessionId && !force)) {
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
    // 跟随当前会话所属工作区，保证「新对话」落在正在查看的工作区里。
    if (data && data.workspace_id) {
      state.workspaceId = data.workspace_id;
      writeStorage(STORAGE_KEYS.workspace, data.workspace_id);
    }
    // 仅在仍停留在该会话时更新顶栏，避免异步返回时覆盖别的会话标题。
    if (data && data.title && sessionId === state.sessionId) {
      applyTitle(data.title);
    }
  } catch (error) {
    console.debug("无法获取会话标题", error);
  }
}

/* 工作区列表：拉取并同步当前选中的工作区（优先沿用已选 / 上次选中 / 第一个）。 */
export async function loadWorkspaces() {
  const response = await api("/workspaces");
  const workspaces = await response.json();
  state.workspaces = Array.isArray(workspaces) ? workspaces : [];
  const stored = readStorage(STORAGE_KEYS.workspace);
  const current =
    state.workspaces.find((item) => item.id === state.workspaceId)?.id ||
    state.workspaces.find((item) => item.id === stored)?.id ||
    state.workspaces[0]?.id ||
    null;
  state.workspaceId = current;
  if (current) {
    writeStorage(STORAGE_KEYS.workspace, current);
  }
  return state.workspaces;
}

/* 最近一次拉到的会话列表与搜索词：输入过滤时不必重新请求接口。 */
let cachedSessions = null;
let sessionQuery = "";

/* 侧栏搜索框输入变化时调用：在已拉到的列表上做本地过滤。 */
export function setSessionQuery(value) {
  sessionQuery = String(value ?? "");
  if (cachedSessions) {
    renderSessionList(cachedSessions, state.workspaces);
  }
}

/* 侧栏历史列表：拉取所有会话并按工作区分组渲染。 */
export async function refreshSessionList() {
  if (!els.sessionList) {
    return null;
  }
  try {
    if (!state.workspaces.length) {
      await loadWorkspaces();
    }
    const response = await api("/sessions");
    const sessions = await response.json();
    cachedSessions = Array.isArray(sessions) ? sessions : [];
    renderSessionList(cachedSessions, state.workspaces);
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

/* 回合结束后按需轮询会话标题。
 *
 * 标题已改为后台生成（流在 done 就关闭，不再等标题），所以这里在收到
 * done.title_pending 时做一次有界轮询：拿到标题就更新顶栏并刷新侧栏，拿不到
 * （失败/超时）就放弃。按 sessionId 去重，避免同一会话叠加多个轮询。 */
const titlePolls = new Map(); // sessionId -> timerId

export function pollSessionTitleAfterTurn(
  sessionId,
  { attempts = 10, interval = 600 } = {},
) {
  if (!sessionId) {
    return;
  }
  const existing = titlePolls.get(sessionId);
  if (existing) {
    window.clearTimeout(existing);
  }
  let remaining = attempts;
  const schedule = () => {
    const timer = window.setTimeout(check, interval);
    titlePolls.set(sessionId, timer);
  };
  const check = async () => {
    remaining -= 1;
    try {
      const response = await api(`/sessions/${encodeURIComponent(sessionId)}`);
      const data = await response.json();
      if (data && data.title) {
        titlePolls.delete(sessionId);
        if (sessionId === state.sessionId) {
          applyTitle(data.title);
        }
        scheduleRefreshSessionList();
        return;
      }
    } catch (error) {
      console.debug("轮询会话标题失败", error);
    }
    if (remaining > 0) {
      schedule();
    } else {
      titlePolls.delete(sessionId);
    }
  };
  schedule();
}

const taskPolls = new Map();

/* 后台任务挂起后：轮询会话状态，等续跑完成再重新加载该会话的消息。 */
export function pollTaskContinuation(
  sessionId,
  { attempts = 300, interval = 1500 } = {},
) {
  if (!sessionId) {
    return;
  }
  const existing = taskPolls.get(sessionId);
  if (existing) {
    window.clearTimeout(existing);
  }
  let remaining = attempts;
  const schedule = () => {
    taskPolls.set(sessionId, window.setTimeout(check, interval));
  };
  const check = async () => {
    remaining -= 1;
    try {
      const response = await api(
        `/sessions/${encodeURIComponent(sessionId)}/status`,
      );
      const data = await response.json();
      if (data && !data.pending_continuation) {
        taskPolls.delete(sessionId);
        if (sessionId === state.sessionId) {
          // 当前会话也要重新拉历史（openSession 的常规入口会因同会话而 return）。
          await openSession(sessionId, { force: true });
        }
        scheduleRefreshSessionList();
        return;
      }
    } catch (error) {
      console.debug("轮询后台任务状态失败", error);
    }
    if (remaining > 0) {
      schedule();
    } else {
      taskPolls.delete(sessionId);
    }
  };
  schedule();
}

/* 折叠的工作区 id 集合（持久化到 localStorage）。 */
function readCollapsedWorkspaces() {
  try {
    const raw = readStorage(STORAGE_KEYS.collapsedWorkspaces);
    const parsed = raw ? JSON.parse(raw) : [];
    return new Set(Array.isArray(parsed) ? parsed : []);
  } catch (_) {
    return new Set();
  }
}

function toggleCollapsedWorkspace(workspaceId) {
  const collapsed = readCollapsedWorkspaces();
  if (collapsed.has(workspaceId)) {
    collapsed.delete(workspaceId);
  } else {
    collapsed.add(workspaceId);
  }
  writeStorage(
    STORAGE_KEYS.collapsedWorkspaces,
    JSON.stringify([...collapsed]),
  );
}

function renderSessionList(sessions, workspaces) {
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
  // 本地也补一行，避免切换后“凭空消失”。其工作区按当前选择推断。
  const extras = [];
  const candidates = [...streamingSessionIds(), state.sessionId];
  for (const id of candidates) {
    if (id && !serverIds.has(id) && !extras.some((item) => item.session_id === id)) {
      extras.push({
        session_id: id,
        title: null,
        updated_at: null,
        workspace_id: state.workspaceId,
      });
    }
  }
  const merged = [...extras, ...serverList];

  // 搜索词非空时只保留匹配的会话（按标题 / 会话 ID 匹配）；过滤是纯本地的。
  const searching = Boolean(sessionQuery.trim());
  const visibleSessions = searching
    ? filterSessionsByQuery(merged, sessionQuery)
    : merged;

  // 把会话按工作区归类；空工作区稍后按规则决定是否展示。
  const groups = Array.isArray(workspaces) && workspaces.length ? workspaces : [];
  const buckets = new Map(groups.map((item) => [item.id, []]));
  const orphans = [];
  for (const item of visibleSessions) {
    const ws = item.workspace_id;
    if (ws && buckets.has(ws)) {
      buckets.get(ws).push(item);
    } else {
      orphans.push(item);
    }
  }

  const collapsed = readCollapsedWorkspaces();
  // 空工作区自动隐藏：仅保留有会话的、当前所在的、或唯一的工作区。
  // 搜索时只显示有匹配项的工作区，并忽略折叠状态，避免匹配项被藏起来。
  const visibleGroups = groups.filter((workspace) => {
    const rows = buckets.get(workspace.id) || [];
    if (searching) {
      return rows.length > 0;
    }
    if (rows.length) {
      return true;
    }
    return workspace.id === state.workspaceId || groups.length === 1;
  });

  for (const workspace of visibleGroups) {
    const rows = buckets.get(workspace.id) || [];
    list.append(
      buildWorkspaceGroup(workspace, rows, {
        collapsed: !searching && collapsed.has(workspace.id),
      }),
    );
  }
  if (orphans.length) {
    list.append(
      buildWorkspaceGroup(
        { id: null, name: "未分组", root: null },
        orphans,
        { manageable: false, collapsed: false },
      ),
    );
  }
  // 极端兜底：没有任何工作区却有会话，也要能看到它们。
  if (!groups.length && !orphans.length && visibleSessions.length) {
    for (const item of visibleSessions) {
      list.append(buildSessionRow(item));
    }
  }
  if (searching && visibleSessions.length === 0) {
    const empty = document.createElement("div");
    empty.className = "session-search-empty";
    empty.textContent = "没有匹配的会话";
    list.append(empty);
  }

  // 「新对话」固定落在当前工作区：把目标写进提示，避免与工作区「＋」混淆。
  if (els.newChat) {
    const active = groups.find((item) => item.id === state.workspaceId);
    els.newChat.title = active
      ? `在当前工作区「${active.name}」新建对话`
      : "新建对话";
  }
  renderWorkspacePath(groups);
}

/* 顶栏右侧显示当前会话的工作目录：文件与 shell 工具都在这个目录下执行。 */
function renderWorkspacePath(groups = state.workspaces) {
  if (!els.chatCwd || !els.chatCwdPath) {
    return;
  }
  const active = (Array.isArray(groups) ? groups : []).find(
    (item) => item.id === state.workspaceId,
  );
  const root = active?.root || "";
  els.chatCwd.hidden = !root;
  els.chatCwdPath.textContent = shortenPath(root);
  els.chatCwdPath.title = root;
}

/* 单个工作区分组：折叠箭头 + 名称 + 会话数 + hover 操作（新建对话 / 删除）。 */
function buildWorkspaceGroup(
  workspace,
  sessions,
  { manageable = true, collapsed = false } = {},
) {
  const group = document.createElement("section");
  group.className = "workspace-group";
  if (workspace.id && workspace.id === state.workspaceId) {
    group.classList.add("active-workspace");
  }
  if (collapsed) {
    group.classList.add("collapsed");
  }

  const header = document.createElement("div");
  header.className = "workspace-header";

  let chevron = null;
  if (workspace.id) {
    chevron = document.createElement("button");
    chevron.type = "button";
    chevron.className = "workspace-chevron";
    chevron.setAttribute("aria-label", collapsed ? "展开工作区" : "收起工作区");
    chevron.title = collapsed ? "展开" : "收起";
    chevron.innerHTML =
      '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
      'stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">' +
      '<path d="M9 6l6 6-6 6"/></svg>';
    chevron.addEventListener("click", (event) => {
      event.stopPropagation();
      toggleCollapsedWorkspace(workspace.id);
      refreshSessionList();
    });
  }

  const name = document.createElement("span");
  name.className = "workspace-name";
  name.textContent = workspace.name || "未命名工作区";
  name.title = workspace.root
    ? `${workspace.root} · 双击重命名`
    : "双击重命名";
  if (manageable && workspace.id) {
    name.addEventListener("dblclick", (event) => {
      event.stopPropagation();
      renameWorkspacePrompt(workspace);
    });
  }

  const count = document.createElement("span");
  count.className = "workspace-count";
  count.textContent = String(sessions.length);

  const actions = document.createElement("div");
  actions.className = "workspace-actions";

  if (workspace.id) {
    const add = document.createElement("button");
    add.type = "button";
    add.className = "workspace-action";
    add.title = "在此工作区新建对话";
    add.setAttribute("aria-label", "在此工作区新建对话");
    add.innerHTML =
      '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
      'stroke-width="2" stroke-linecap="round"><path d="M12 5v14M5 12h14"/></svg>';
    add.addEventListener("click", (event) => {
      event.stopPropagation();
      startChatInWorkspace(workspace.id);
    });
    actions.append(add);
  }

  if (manageable && workspace.id) {
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "workspace-action danger";
    remove.title = "删除工作区";
    remove.setAttribute("aria-label", "删除工作区");
    remove.innerHTML =
      '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
      'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">' +
      '<path d="M4 7h16M9 7V5a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2M6 7l1 12a1 1 0 0 0 1 1h8a1 1 0 0 0 1-1l1-12"/></svg>';
    remove.addEventListener("click", (event) => {
      event.stopPropagation();
      deleteWorkspacePrompt(workspace);
    });
    actions.append(remove);
  }

  header.append(...(chevron ? [chevron] : []), name, count, actions);

  const body = document.createElement("div");
  body.className = "workspace-sessions";
  if (sessions.length) {
    for (const item of sessions) {
      body.append(buildSessionRow(item));
    }
  } else {
    const empty = document.createElement("div");
    empty.className = "workspace-empty";
    empty.textContent = "暂无会话";
    body.append(empty);
  }

  group.append(header, body);
  return group;
}

/* 在指定工作区里新建对话（若当前会话是空的则顺手替换）。 */
async function startChatInWorkspace(workspaceId) {
  closeSidebar();
  state.workspaceId = workspaceId;
  writeStorage(STORAGE_KEYS.workspace, workspaceId);
  const previous = state.sessionId;
  saveDraft(previous);
  refundQueueToSession(previous);
  const replaces =
    previous && !hasDraft(previous) && !isStreaming(previous) ? previous : null;
  try {
    await createNewSession({ replaces, workspaceId });
  } catch (error) {
    markConnectionError(error);
    toast(`创建会话失败：${error.message}`, "error");
  }
}

/* 从路径里取末段作为默认工作区名。 */
function basenameOf(path) {
  const parts = String(path || "")
    .split(/[\\/]+/)
    .filter(Boolean);
  return parts.length ? parts[parts.length - 1] : "工作区";
}

export async function createWorkspace(name, root) {
  const response = await api("/workspaces", {
    method: "POST",
    body: JSON.stringify({ name, root }),
  });
  return response.json();
}

/* 双击工作区名重命名（应用内弹窗）。 */
async function renameWorkspacePrompt(workspace) {
  const values = await formModal({
    title: "重命名工作区",
    submitText: "保存",
    fields: [
      {
        name: "name",
        label: "名称",
        value: workspace.name || "",
        required: true,
      },
    ],
    onSubmit: async (input) => {
      if (input.name === workspace.name) {
        return;
      }
      await api(`/workspaces/${encodeURIComponent(workspace.id)}`, {
        method: "PATCH",
        body: JSON.stringify({ name: input.name }),
      });
    },
  });
  if (!values) {
    return;
  }
  await loadWorkspaces();
  await refreshSessionList();
  if (values.name !== workspace.name) {
    toast("已重命名工作区");
  }
}

/* 顶部「新建工作区」：内置目录浏览器选择目录 + 可选填名称，创建后切过去并开新对话。 */
export async function promptAndCreateWorkspace() {
  closeSidebar();
  let created = null;
  const values = await workspaceFormModal({
    onSubmit: async ({ root, name }) => {
      created = await createWorkspace(name || basenameOf(root), root);
    },
  });
  if (!values || !created) {
    return;
  }
  await loadWorkspaces();
  state.workspaceId = created.id;
  writeStorage(STORAGE_KEYS.workspace, created.id);
  toast("已新建工作区");
  await startChatInWorkspace(created.id);
}

/* 删除工作区：应用内二次确认后级联删除其下所有会话。 */
async function deleteWorkspacePrompt(workspace) {
  const ok = await confirmModal({
    title: "删除工作区",
    message: `确定删除工作区「${workspace.name || "未命名工作区"}」及其下所有会话？此操作不可撤销。`,
    confirmText: "删除",
    danger: true,
  });
  if (!ok) {
    return;
  }
  try {
    await api(`/workspaces/${encodeURIComponent(workspace.id)}`, {
      method: "DELETE",
    });
  } catch (error) {
    markConnectionError(error);
    toast(`删除工作区失败：${error.message}`, "error");
    return;
  }
  if (state.workspaceId === workspace.id) {
    state.workspaceId = null;
    removeStorage(STORAGE_KEYS.workspace);
  }
  await loadWorkspaces();
  const remaining = await refreshSessionList();
  const ids = new Set(
    (Array.isArray(remaining) ? remaining : []).map((item) => item.session_id),
  );
  // 当前会话若随工作区一起被删，则新建一个，避免界面停在已不存在的会话上。
  if (state.sessionId && !ids.has(state.sessionId) && !isStreaming(state.sessionId)) {
    const gone = state.sessionId;
    state.sessionId = null;
    removeStorage(STORAGE_KEYS.session);
    removeView(gone);
    try {
      await createNewSession({ greeting: false });
    } catch (error) {
      markConnectionError(error);
    }
  }
  toast("已删除工作区");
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
  // 菜单贴着列表底部时会被列表的滚动容器裁掉：下方放不下就向上展开。
  const listBox = els.sessionList?.getBoundingClientRect();
  const menuBox = menu.getBoundingClientRect();
  menu.classList.toggle(
    "open-up",
    Boolean(listBox) && menuBox.bottom > listBox.bottom,
  );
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
  const ok = await confirmModal({
    title: "删除会话",
    message: "确定删除这个会话？聊天记录将被永久删除，此操作不可撤销。",
    confirmText: "删除",
    danger: true,
  });
  if (!ok) {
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
