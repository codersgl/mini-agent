import test from "node:test";
import assert from "node:assert/strict";
import {
  DEFAULT_THEME_MODE,
  normalizeThemeMode,
  resolveTheme,
} from "../js/core/themeMode.js";

test("normalizeThemeMode keeps known modes and defaults the rest", () => {
  assert.equal(normalizeThemeMode("light"), "light");
  assert.equal(normalizeThemeMode("dark"), "dark");
  assert.equal(normalizeThemeMode("system"), "system");
  assert.equal(normalizeThemeMode(""), DEFAULT_THEME_MODE);
  assert.equal(normalizeThemeMode("purple"), DEFAULT_THEME_MODE);
  assert.equal(normalizeThemeMode(undefined), DEFAULT_THEME_MODE);
});

test("resolveTheme honours explicit modes regardless of system preference", () => {
  assert.equal(resolveTheme("light", true), "light");
  assert.equal(resolveTheme("light", false), "light");
  assert.equal(resolveTheme("dark", true), "dark");
  assert.equal(resolveTheme("dark", false), "dark");
});

test("resolveTheme follows system preference in system mode", () => {
  assert.equal(resolveTheme("system", true), "dark");
  assert.equal(resolveTheme("system", false), "light");
  // 非法值按默认（跟随系统）处理。
  assert.equal(resolveTheme("nope", true), "dark");
  assert.equal(resolveTheme("nope", false), "light");
});
