/* 全局可变状态。 */

export const state = {
  /* 当前正在查看的会话。 */
  sessionId: null,
  /* 是否有会话正在生成（全局同一时刻只允许一条流）。 */
  streaming: false,
  /* 正在生成的那个会话 id；null 表示当前没有生成任务。 */
  streamSessionId: null,
  streamStartedAt: 0,
  abortController: null,
  /* 正在创建会话（异步等待期间避免重复提交同一句话）。 */
  starting: false,
  /* 生成期间回车排队的下一条消息及其所属会话。 */
  queued: null,
  queuedSessionId: null,
};
