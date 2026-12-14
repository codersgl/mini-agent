/* 主题模式解析：把「亮色 / 暗色 / 跟随系统」映射为实际生效的主题。
 *
 * 与 DOM 无关，便于单元测试；ui/theme.js 与 index.html 的内联脚本共用同一套规则，
 * 保证首屏预渲染与运行时切换一致。返回 web 概览。
 */

export const THEME_MODES = [
  { value: "light", label: "亮色" },
  { value: "dark", label: "暗色" },
  { value: "system", label: "跟随系统" },
];

export const DEFAULT_THEME_MODE = "system";

/* 只接受已知模式，非法值（旧版写入 / 手改）落回默认「跟随系统」。 */
export function normalizeThemeMode(value) {
  return THEME_MODES.some((mode) => mode.value === value)
    ? value
    : DEFAULT_THEME_MODE;
}

/* 解析为实际主题（light / dark）：system 时按系统偏好决定。 */
export function resolveTheme(mode, prefersDark) {
  const normalized = normalizeThemeMode(mode);
  if (normalized === "dark") {
    return "dark";
  }
  if (normalized === "light") {
    return "light";
  }
  return prefersDark ? "dark" : "light";
}
