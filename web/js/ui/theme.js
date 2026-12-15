/* 亮/暗主题切换，支持「跟随系统」模式。 */

import { STORAGE_KEYS } from "../core/config.js";
import { els } from "../core/dom.js";
import { readStorage, writeStorage } from "../core/storage.js";
import { normalizeThemeMode, resolveTheme } from "../core/themeMode.js";

const THEME_COLORS = { light: "#f4f5f3", dark: "#101214" };
const darkQuery = window.matchMedia("(prefers-color-scheme: dark)");

/* 本地记住的模式（light / dark / system）。 */
export function currentThemeMode() {
  return normalizeThemeMode(readStorage(STORAGE_KEYS.theme));
}

/* 应用某个模式；persist 为真时写入 localStorage（跟随系统变化重绘时不写）。 */
export function applyTheme(mode, persist = true) {
  const normalized = normalizeThemeMode(mode);
  if (persist) {
    writeStorage(STORAGE_KEYS.theme, normalized);
  }
  document.documentElement.dataset.themeMode = normalized;
  paint(normalized);
}

/* 仅按当前模式重绘实际主题，不触碰存储（系统主题变化时使用）。 */
function paint(mode) {
  const effective = resolveTheme(mode, darkQuery.matches);
  document.documentElement.dataset.theme = effective;

  const label = effective === "dark" ? "切换到亮色主题" : "切换到暗色主题";
  els.themeToggle?.setAttribute("aria-label", label);
  if (els.themeToggle) {
    els.themeToggle.title = label;
  }
  els.metaThemeColor?.setAttribute("content", THEME_COLORS[effective]);
}

/* 初始化：回显本地模式，并在「跟随系统」时随系统深浅色变化重绘。 */
export function initTheme() {
  applyTheme(currentThemeMode(), false);

  const onChange = () => {
    if (currentThemeMode() === "system") {
      paint("system");
    }
  };
  if (darkQuery.addEventListener) {
    darkQuery.addEventListener("change", onChange);
  } else if (darkQuery.addListener) {
    // 兼容旧版 Safari。
    darkQuery.addListener(onChange);
  }
}

/* 快速切换：在亮/暗之间互换，并固定为显式选择（脱离跟随系统）。 */
export function toggleTheme() {
  const effective = resolveTheme(currentThemeMode(), darkQuery.matches);
  applyTheme(effective === "dark" ? "light" : "dark");
}
