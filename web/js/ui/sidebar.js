/* 移动端侧栏开合。 */

import { els } from "../core/dom.js";

export function openSidebar() {
  els.sidebar.classList.add("open");
  els.scrim.classList.add("visible");
  els.menuToggle.setAttribute("aria-expanded", "true");
  els.menuToggle.setAttribute("aria-label", "关闭侧栏");
}

export function closeSidebar() {
  els.sidebar.classList.remove("open");
  els.scrim.classList.remove("visible");
  els.menuToggle.setAttribute("aria-expanded", "false");
  els.menuToggle.setAttribute("aria-label", "打开侧栏");
}
