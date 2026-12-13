/* 全局可变状态。 */

export const state = {
  sessionId: null,
  streaming: false,
  streamStartedAt: 0,
  abortController: null,
  /* 生成期间回车排队的下一条消息；本轮正常结束后自动发送。 */
  queued: null,
};
