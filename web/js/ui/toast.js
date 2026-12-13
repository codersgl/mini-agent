/* 轻量 toast 提示。 */

import { els } from "../core/dom.js";

export function toast(message, kind = "info") {
  const node = document.createElement("div");
  node.className = `toast ${kind}`;
  node.textContent = message;
  els.toasts.append(node);

  const delay = kind === "error" ? 4200 : 2600;
  window.setTimeout(() => {
    node.classList.add("leaving");
    window.setTimeout(() => node.remove(), 320);
  }, delay);
}
