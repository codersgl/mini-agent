import test from "node:test";
import assert from "node:assert/strict";
import { computeViewState } from "../js/core/viewState.js";

test("idle: composer is normal and nothing is disabled", () => {
  const view = computeViewState({
    streaming: false,
    streamSessionId: null,
    activeSessionId: "a",
  });
  assert.equal(view.busy, false);
  assert.equal(view.viewingStream, false);
  assert.equal(view.readOnly, false);
  assert.equal(view.showStop, false);
  assert.equal(view.canSend, true);
  assert.equal(view.disableComposer, false);
  assert.equal(view.disableManagement, false);
});

test("viewing the generating session: stop button, can queue, management disabled", () => {
  const view = computeViewState({
    streaming: true,
    streamSessionId: "a",
    activeSessionId: "a",
  });
  assert.equal(view.busy, true);
  assert.equal(view.viewingStream, true);
  assert.equal(view.readOnly, false);
  assert.equal(view.showStop, true);
  assert.equal(view.canSend, true);
  assert.equal(view.disableComposer, false);
  assert.equal(view.disableManagement, true);
});

test("reading another session while one generates: read-only", () => {
  const view = computeViewState({
    streaming: true,
    streamSessionId: "a",
    activeSessionId: "b",
  });
  assert.equal(view.busy, true);
  assert.equal(view.viewingStream, false);
  assert.equal(view.readOnly, true);
  assert.equal(view.showStop, false);
  assert.equal(view.canSend, false);
  assert.equal(view.disableComposer, true);
  assert.equal(view.disableManagement, true);
});

test("streaming flag without a stream session is treated as idle", () => {
  const view = computeViewState({
    streaming: true,
    streamSessionId: null,
    activeSessionId: "a",
  });
  assert.equal(view.busy, false);
  assert.equal(view.readOnly, false);
  assert.equal(view.disableComposer, false);
});
