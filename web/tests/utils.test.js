import test from "node:test";
import assert from "node:assert/strict";
import {
  clipText,
  escapeHtml,
  formatBytes,
  formatDuration,
  formatJson,
  formatTokens,
  shortenPath,
} from "../js/core/utils.js";

test("formatDuration", () => {
  assert.equal(formatDuration(0), "0ms");
  assert.equal(formatDuration(500), "500ms");
  assert.equal(formatDuration(1500), "1.5s");
  assert.equal(formatDuration(65000), "1m 5s");
  assert.equal(formatDuration(-1), "0s");
  assert.equal(formatDuration(Infinity), "0s");
});

test("formatBytes", () => {
  assert.equal(formatBytes(512), "512 B");
  assert.equal(formatBytes(1536), "1.5 KB");
  assert.equal(formatBytes(2 * 1024 * 1024), "2.0 MB");
});

test("formatTokens", () => {
  assert.equal(formatTokens(0), "0");
  assert.equal(formatTokens(-5), "0");
  assert.equal(formatTokens(999), "999");
  assert.equal(formatTokens(1500), "1.5k");
  assert.equal(formatTokens(15000), "15k");
  assert.equal(formatTokens(1_200_000), "1.2m");
  assert.equal(formatTokens(Number.NaN), "0");
});

test("formatJson handles circular values", () => {
  const value = {};
  value.self = value;
  assert.equal(formatJson(value), "[object Object]");
  assert.equal(formatJson({ a: 1 }), '{\n  "a": 1\n}');
});

test("escapeHtml", () => {
  assert.equal(
    escapeHtml('<a href="x">&'),
    "&lt;a href=&quot;x&quot;&gt;&amp;",
  );
  assert.equal(escapeHtml("'"), "&#39;");
});

test("clipText collapses whitespace and truncates by code points", () => {
  assert.equal(clipText("  a\n  b\t c ", 10), "a b c");
  assert.equal(clipText("abcdef", 6), "abcdef");
  assert.equal(clipText("abcdef", 5), "abcd…");
  assert.equal(clipText("🙂🙂🙂🙂", 3), "🙂🙂…");
  assert.equal(clipText(null, 5), "");
});

test("shortenPath keeps short paths and trims long ones to the last two segments", () => {
  assert.equal(shortenPath(""), "");
  assert.equal(shortenPath("/home/me/app"), "/home/me/app");
  assert.equal(shortenPath("/a"), "/a");
  assert.equal(
    shortenPath("/home/codersgl/personal/some/very/long/project/name"),
    "/…/project/name",
  );
  assert.equal(
    shortenPath("C:\\Users\\me\\Documents\\projects\\some\\deep\\my-app"),
    "C:\\…\\deep\\my-app",
  );
  // 只有两段时没有可省略的前缀，原样返回。
  assert.equal(shortenPath("/me/app", 4), "/me/app");
});
