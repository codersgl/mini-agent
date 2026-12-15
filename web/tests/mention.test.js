import test from "node:test";
import assert from "node:assert/strict";
import {
  applyMention,
  extractMentionQuery,
  formatMention,
} from "../js/core/mention.js";

test("extractMentionQuery finds the @ query at the caret", () => {
  const text = "请看 @src/app.py 这个文件";
  const caret = text.indexOf("@") + "src/app.py".length + 1;
  assert.deepEqual(extractMentionQuery(text, caret), {
    start: text.indexOf("@"),
    end: caret,
    query: "src/app.py",
  });
});

test("extractMentionQuery accepts a lone @ and an empty query", () => {
  assert.deepEqual(extractMentionQuery("@", 1), { start: 0, end: 1, query: "" });
  assert.deepEqual(extractMentionQuery("@src", 4), {
    start: 0,
    end: 4,
    query: "src",
  });
});

test("extractMentionQuery rejects text outside an @ mention", () => {
  assert.equal(extractMentionQuery("hello", 5), null);
  assert.equal(extractMentionQuery("hello @src world", 16), null);
  assert.equal(extractMentionQuery("foo@bar.com", 11), null);
  assert.equal(extractMentionQuery("", 0), null);
});

test("extractMentionQuery works next to CJK text and after newlines", () => {
  const cjk = "看下@src/a.py";
  assert.deepEqual(extractMentionQuery(cjk, cjk.length), {
    start: 2,
    end: cjk.length,
    query: "src/a.py",
  });
  const line = "hello\n@main.py";
  assert.deepEqual(extractMentionQuery(line, line.length), {
    start: 6,
    end: line.length,
    query: "main.py",
  });
});

test("extractMentionQuery only uses the last @ in the current word", () => {
  const text = "a @x @y";
  assert.deepEqual(extractMentionQuery(text, text.length), {
    start: text.lastIndexOf("@"),
    end: text.length,
    query: "y",
  });
  assert.equal(extractMentionQuery("a @x@y", 6), null);
});

test("formatMention quotes paths with whitespace", () => {
  assert.equal(formatMention("src/app.py"), "@src/app.py");
  assert.equal(formatMention("a b.txt"), '@"a b.txt"');
  assert.equal(formatMention(""), "@");
});

test("applyMention replaces the query and leaves the caret after the mention", () => {
  const text = "看看 @ap 这个";
  const start = text.indexOf("@");
  const mention = { start, end: start + 3, query: "ap" };
  const result = applyMention(text, mention, "src/app.py");
  assert.equal(result.text, "看看 @src/app.py 这个");
  assert.equal(result.caret, "看看 @src/app.py".length);
});

test("applyMention adds a space when the text continues", () => {
  const result = applyMention("@ap", { start: 0, end: 3, query: "ap" }, "a.py");
  assert.equal(result.text, "@a.py ");
  assert.equal(result.caret, 6);
});
