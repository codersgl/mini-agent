/* 生成中切换会话时的视图/输入区状态推导。
 *
 * 与 DOM 无关，便于单元测试。核心约束：同一时刻只有一条生成流；用户可以在
 * 生成期间切换到别的会话查看（只读），但不能在别的会话里再发消息（那属于
 * 「跨会话并行」，是后续能力）。
 */

export function computeViewState({
  streaming,
  streamSessionId,
  activeSessionId,
}) {
  const busy = Boolean(streaming) && Boolean(streamSessionId);
  const viewingStream = busy && streamSessionId === activeSessionId;
  const readOnly = busy && !viewingStream;

  return {
    /* 是否有生成任务在进行。 */
    busy,
    /* 正在查看的是不是那个正在生成的会话。 */
    viewingStream,
    /* 正在查看别的会话、当前为只读（不能发送）。 */
    readOnly,
    /* 是否显示停止按钮（只有正在查看生成中的会话才显示）。 */
    showStop: viewingStream,
    /* 是否可以发送/排队：只读时不行。 */
    canSend: !readOnly,
    /* 是否禁用输入框与发送按钮：只读时禁用。 */
    disableComposer: readOnly,
    /* 是否禁用新建/重置/删除/设置/压缩等管理操作：生成期间一律禁用。 */
    disableManagement: busy,
  };
}
