/* 发送快捷键偏好：决定按什么键提交输入框。纯函数，便于单元测试。
 *
 * - `enter`：Enter 发送，Shift+Enter 换行（默认行为）；
 * - `mod-enter`：Enter 换行，⌘/Ctrl+Enter 发送，适合习惯多行编辑的用户。
 */

export const SEND_MODES = [
  { value: "enter", label: "Enter", hint: "Enter 发送，Shift+Enter 换行" },
  {
    value: "mod-enter",
    label: "⌘/Ctrl+Enter",
    hint: "Enter 换行，⌘/Ctrl+Enter 发送",
  },
];

export const DEFAULT_SEND_MODE = "enter";

export function normalizeSendMode(value) {
  return SEND_MODES.some((mode) => mode.value === value)
    ? value
    : DEFAULT_SEND_MODE;
}

/* 判断一次 keydown 是否应提交输入框。
 * 传入 event-like 对象（只读取所需字段），便于在 Node 中直接测试。 */
export function isSubmitKey(event, mode) {
  const {
    key,
    shiftKey = false,
    metaKey = false,
    ctrlKey = false,
    altKey = false,
    isComposing = false,
    keyCode = 0,
  } = event || {};

  if (key !== "Enter" || isComposing || keyCode === 229) {
    return false;
  }

  const modifier = metaKey || ctrlKey;
  if (normalizeSendMode(mode) === "mod-enter") {
    return modifier && !shiftKey && !altKey;
  }
  return !shiftKey && !modifier && !altKey;
}
