/* 亮/暗主题切换。 */

import { STORAGE_KEYS } from "../core/config.js";
import { els } from "../core/dom.js";
import { writeStorage } from "../core/storage.js";

const THEME_COLORS = { light: "#f2efe6", dark: "#121511" };

export function applyTheme(theme, persist = true) {
  const next = theme === "dark" ? "dark" : "light";
  document.documentElement.dataset.theme = next;
  if (persist) {
    writeStorage(STORAGE_KEYS.theme, next);
  }

  const label = next === "dark" ? "切换到亮色主题" : "切换到暗色主题";
  els.themeToggle.setAttribute("aria-label", label);
  els.themeToggle.title = label;
  els.metaThemeColor?.setAttribute("content", THEME_COLORS[next]);
}
