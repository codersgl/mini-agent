import test from "node:test";
import assert from "node:assert/strict";
import { computeViewState } from "../js/core/viewState.js";

test("idle: nothing generating, composer usable, no stop", () => {
  const view = computeViewState({
    activeSessionId: "a",
    streamingSessionIds: [],
  });
  assert.equal(view.anyBusy, false);
  assert.equal(view.viewingStream, false);
  assert.equal(view.showStop, false);
  assert.equal(view.canSend, true);
  assert.equal(view.disableComposer, false);
  assert.equal(view.disableSessionOps, false);
});

test("viewing the generating session: stop button, can send (queue), session ops disabled", () => {
  const view = computeViewState({
    activeSessionId: "a",
    streamingSessionIds: ["a"],
  });
  assert.equal(view.anyBusy, true);
  assert.equal(view.viewingStream, true);
  assert.equal(view.showStop, true);
  assert.equal(view.canSend, true);
  assert.equal(view.disableComposer, false);
  assert.equal(view.disableSessionOps, true);
});

test("viewing another idle session while one generates: can send (start parallel), no stop", () => {
  const view = computeViewState({
    activeSessionId: "b",
    streamingSessionIds: ["a"],
  });
  assert.equal(view.anyBusy, true);
  assert.equal(view.viewingStream, false);
  assert.equal(view.showStop, false);
  assert.equal(view.canSend, true);
  assert.equal(view.disableComposer, false);
  assert.equal(view.disableSessionOps, false);
});

test("multiple sessions generating: viewing one is a normal streaming view", () => {
  const view = computeViewState({
    activeSessionId: "b",
    streamingSessionIds: ["a", "b"],
  });
  assert.equal(view.anyBusy, true);
  assert.equal(view.viewingStream, true);
  assert.equal(view.showStop, true);
  assert.equal(view.disableSessionOps, true);
});

test("no active session: not viewing a stream, still can send", () => {
  const view = computeViewState({
    activeSessionId: null,
    streamingSessionIds: ["a"],
  });
  assert.equal(view.anyBusy, true);
  assert.equal(view.viewingStream, false);
  assert.equal(view.showStop, false);
  assert.equal(view.canSend, true);
  assert.equal(view.disableComposer, false);
});
