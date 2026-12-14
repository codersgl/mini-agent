/* 剪贴板：优先 Clipboard API，非安全上下文回退到 execCommand。 */

import { state } from "../core/state.js";
import { toast } from "./toast.js";

export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch (_) {
    // Fall through to the legacy path (e.g. non-secure contexts).
  }

  const area = document.createElement("textarea");
  area.value = text;
  area.setAttribute("readonly", "");
  area.style.position = "fixed";
  area.style.opacity = "0";
  document.body.append(area);
  area.select();

  let copied = false;
  try {
    copied = document.execCommand("copy");
  } catch (_) {
    copied = false;
  }
  area.remove();
  return copied;
}

export async function copySessionId() {
  if (!state.sessionId) {
    return;
  }
  const copied = await copyText(state.sessionId);
  toast(copied ? "会话 ID 已复制" : "复制失败", copied ? "info" : "error");
}

export async function copyCode(codeElement, button) {
  const copied = await copyText(codeElement.textContent || "");
  if (!copied) {
    toast("复制失败", "error");
    return;
  }

  const original = button.textContent;
  button.textContent = "已复制";
  window.setTimeout(() => {
    button.textContent = original;
  }, 1400);
}

/* 复制一条消息的原始文本（Markdown 源码而非渲染后的 textContent）。 */
export async function copyMessage(text, button) {
  const copied = await copyText(text || "");
  if (!copied) {
    toast("复制失败", "error");
    return;
  }
  const original = button.textContent;
  button.textContent = "已复制";
  window.setTimeout(() => {
    button.textContent = original;
  }, 1400);
}
