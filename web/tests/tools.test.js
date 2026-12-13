import test from "node:test";
import assert from "node:assert/strict";
import { summarizeCall } from "../js/chat/tools.js";

test("summarizeCall shows the key argument per tool", () => {
  assert.equal(summarizeCall("bash", { command: "ls -la" }), "$ ls -la");
  assert.equal(
    summarizeCall("read_file", { path: "web/js/main.js" }),
    "web/js/main.js",
  );
  assert.equal(
    summarizeCall("read_file", { path: "a.py", offset: 10, limit: 5 }),
    "a.py:10-14",
  );
  assert.equal(
    summarizeCall("read_file", { path: "a.py", offset: 10 }),
    "a.py:10",
  );
  assert.equal(summarizeCall("write_file", { path: "a.txt", content: "x" }), "a.txt");
  assert.equal(summarizeCall("list_dir", {}), ".");
  assert.equal(
    summarizeCall("grep", { pattern: "TODO", path: "src" }),
    "TODO · src",
  );
  assert.equal(summarizeCall("grep", { pattern: "TODO", path: "." }), "TODO");
  assert.equal(summarizeCall("echo", { text: "hi" }), "hi");
});

test("summarizeCall keeps multi-line values on one line", () => {
  assert.equal(
    summarizeCall("bash", { command: "cat <<EOF\nhello\nEOF" }),
    "$ cat <<EOF …",
  );
  assert.equal(summarizeCall("read_file", { path: "" }), "");
  assert.equal(summarizeCall("custom", { n: 1, label: "x" }), "x");
  assert.equal(summarizeCall("custom", { n: 1 }), "");
});
