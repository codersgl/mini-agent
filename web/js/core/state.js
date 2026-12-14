/* 全局可变状态。
 *
 * 支持「跨会话并行」：每个会话各有一条独立的生成流，按 sessionId 记录在
 * `streams` 里，互不阻塞。
 */

export const state = {
  /* 当前正在查看的会话。 */
  sessionId: null,
  /* 当前选中的工作区 id（新建会话落到该工作区）。 */
  workspaceId: null,
  /* 已知工作区列表：{ id, name, root }。由 loadWorkspaces 拉取。 */
  workspaces: [],
  /* 正在生成的会话：sessionId -> { abortController, startedAt }。
     同一时刻允许多个会话各自生成（跨会话并行）。 */
  streams: new Map(),
  /* 正在创建会话（异步等待期间避免重复提交同一句话）。 */
  starting: false,
  /* 生成期间回车排队的下一条消息及其所属会话。
     同一时刻至多一条，跟随当前查看的生成中会话；离开会话时退回其草稿。 */
  queued: null,
  queuedSessionId: null,
};

/* 某会话是否正在生成；省略参数时判断当前查看的会话。 */
export function isStreaming(sessionId = state.sessionId) {
  return sessionId != null && state.streams.has(sessionId);
}

/* 当前所有正在生成的会话 id。 */
export function streamingSessionIds() {
  return [...state.streams.keys()];
}
