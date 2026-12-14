import test from "node:test";
import assert from "node:assert/strict";
import {
  filterSessionsByQuery,
  normalizeSessionQuery,
  sessionMatchesQuery,
} from "../js/core/sessionSearch.js";

const sessions = [
  { session_id: "s-1", title: "修复登录 Bug" },
  { session_id: "abc-2", title: "Write tests" },
  { session_id: "s-3", title: null },
];

test("normalizeSessionQuery trims and lowercases", () => {
  assert.equal(normalizeSessionQuery("  Hello  "), "hello");
  assert.equal(normalizeSessionQuery(null), "");
});

test("matches title case-insensitively", () => {
  assert.equal(sessionMatchesQuery(sessions[0], "登录"), true);
  assert.equal(sessionMatchesQuery(sessions[1], "WRITE"), true);
  assert.equal(sessionMatchesQuery(sessions[1], "登录"), false);
});

test("matches session id and handles missing title", () => {
  assert.equal(sessionMatchesQuery(sessions[2], "s-3"), true);
  assert.equal(sessionMatchesQuery(sessions[0], "s-1"), true);
});

test("blank query matches everything without mutating the list", () => {
  const all = filterSessionsByQuery(sessions, "   ");
  assert.equal(all.length, 3);
  assert.notEqual(all, sessions);
});

test("filters to matching sessions", () => {
  assert.deepEqual(
    filterSessionsByQuery(sessions, "test").map((s) => s.session_id),
    ["abc-2"],
  );
  assert.deepEqual(filterSessionsByQuery(sessions, "不存在"), []);
  assert.deepEqual(filterSessionsByQuery(null, "x"), []);
});
