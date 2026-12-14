/* 生成中（可能多个会话并行）时，当前查看会话的视图/输入区状态推导。
 *
 * 与 DOM 无关，便于单元测试。支持「跨会话并行」：同一时刻允许多个会话各自生成。
 * - 查看某个生成中的会话：可继续输入（回车排队下一条），显示停止按钮；
 * - 查看非生成中的会话：可直接发送，开启一条新的并行生成；
 * - 只有当前查看的会话正在生成时，才禁用它的重置/压缩/思考强度等会话级操作。
 */

export function computeViewState({ activeSessionId, streamingSessionIds = [] }) {
  const streaming = new Set(streamingSessionIds);
  const viewingStream =
    activeSessionId != null && streaming.has(activeSessionId);

  return {
    /* 是否有任意会话在生成。 */
    anyBusy: streaming.size > 0,
    /* 正在查看的是不是某个生成中的会话。 */
    viewingStream,
    /* 是否显示停止按钮（仅当正在查看的会话正在生成）。 */
    showStop: viewingStream,
    /* 任何情况下都可以在当前会话发送：非生成中则开启新流，生成中则排队。 */
    canSend: true,
    /* 输入区不禁用：生成中仍可输入以排队。 */
    disableComposer: false,
    /* 会话级管理操作（重置 / 压缩 / 切换思考强度）在当前会话生成期间禁用。 */
    disableSessionOps: viewingStream,
  };
}
