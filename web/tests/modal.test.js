import test from "node:test";
import assert from "node:assert/strict";
import { trapTabKey } from "../js/ui/modal.js";

function fakeFocusable() {
  return {
    focusCalled: 0,
    focus() {
      this.focusCalled += 1;
    },
    getClientRects() {
      return [{}];
    },
  };
}

function withDialog(fn) {
  const first = fakeFocusable();
  const last = fakeFocusable();
  const dialog = {
    querySelectorAll: () => [first, last],
    contains: (element) => element === first || element === last,
    focus() {},
  };
  const previous = globalThis.document;
  globalThis.document = { activeElement: null };
  try {
    fn({ dialog, first, last });
  } finally {
    globalThis.document = previous;
  }
}

test("Tab on the last focusable wraps to the first", () => {
  withDialog(({ dialog, first, last }) => {
    globalThis.document.activeElement = last;
    let prevented = false;
    trapTabKey(dialog, {
      key: "Tab",
      shiftKey: false,
      preventDefault: () => {
        prevented = true;
      },
    });
    assert.equal(prevented, true);
    assert.equal(first.focusCalled, 1);
  });
});

test("Shift+Tab on the first focusable wraps to the last", () => {
  withDialog(({ dialog, first, last }) => {
    globalThis.document.activeElement = first;
    let prevented = false;
    trapTabKey(dialog, {
      key: "Tab",
      shiftKey: true,
      preventDefault: () => {
        prevented = true;
      },
    });
    assert.equal(prevented, true);
    assert.equal(last.focusCalled, 1);
  });
});

test("Tab from outside the dialog moves focus inside", () => {
  withDialog(({ dialog, first }) => {
    globalThis.document.activeElement = {};
    let prevented = false;
    trapTabKey(dialog, {
      key: "Tab",
      shiftKey: false,
      preventDefault: () => {
        prevented = true;
      },
    });
    assert.equal(prevented, true);
    assert.equal(first.focusCalled, 1);
  });
});

test("non-Tab keys are ignored", () => {
  withDialog(({ dialog, first, last }) => {
    globalThis.document.activeElement = last;
    let prevented = false;
    trapTabKey(dialog, {
      key: "Enter",
      shiftKey: false,
      preventDefault: () => {
        prevented = true;
      },
    });
    assert.equal(prevented, false);
    assert.equal(first.focusCalled, 0);
  });
});
