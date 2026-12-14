import test from "node:test";
import assert from "node:assert/strict";
import {
  DEFAULT_SEND_MODE,
  isSubmitKey,
  normalizeSendMode,
} from "../js/core/sendMode.js";

test("normalizeSendMode defaults unknown values", () => {
  assert.equal(normalizeSendMode("enter"), "enter");
  assert.equal(normalizeSendMode("mod-enter"), "mod-enter");
  assert.equal(normalizeSendMode(""), DEFAULT_SEND_MODE);
  assert.equal(normalizeSendMode("space"), DEFAULT_SEND_MODE);
});

test("enter mode: plain Enter submits, Shift/Ctrl Enter do not", () => {
  assert.equal(isSubmitKey({ key: "Enter" }, "enter"), true);
  assert.equal(isSubmitKey({ key: "Enter", shiftKey: true }, "enter"), false);
  assert.equal(isSubmitKey({ key: "Enter", ctrlKey: true }, "enter"), false);
  assert.equal(isSubmitKey({ key: "Enter", metaKey: true }, "enter"), false);
  assert.equal(isSubmitKey({ key: "a" }, "enter"), false);
});

test("mod-enter mode: only Cmd/Ctrl+Enter submits", () => {
  assert.equal(isSubmitKey({ key: "Enter" }, "mod-enter"), false);
  assert.equal(isSubmitKey({ key: "Enter", shiftKey: true }, "mod-enter"), false);
  assert.equal(isSubmitKey({ key: "Enter", metaKey: true }, "mod-enter"), true);
  assert.equal(isSubmitKey({ key: "Enter", ctrlKey: true }, "mod-enter"), true);
});

test("IME composition never submits", () => {
  assert.equal(isSubmitKey({ key: "Enter", isComposing: true }, "enter"), false);
  assert.equal(isSubmitKey({ key: "Enter", keyCode: 229 }, "enter"), false);
  assert.equal(
    isSubmitKey({ key: "Enter", metaKey: true, isComposing: true }, "mod-enter"),
    false,
  );
});

test("isSubmitKey tolerates missing event", () => {
  assert.equal(isSubmitKey(null, "enter"), false);
  assert.equal(isSubmitKey(undefined, "mod-enter"), false);
});
