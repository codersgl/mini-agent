/* 应用内弹窗：替代浏览器原生 alert / prompt / confirm，风格与整体 UI 一致。 */

let titleSeq = 0;

const FOCUSABLE_SELECTOR =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

/* 让 Tab 键在 dialog 内循环，避免 aria-modal 打开时焦点跑到被遮住的背景控件。 */
export function trapTabKey(dialog, event) {
  if (event.key !== "Tab") {
    return;
  }
  const focusable = Array.from(dialog.querySelectorAll(FOCUSABLE_SELECTOR)).filter(
    (element) => element.getClientRects().length > 0,
  );
  if (focusable.length === 0) {
    event.preventDefault();
    dialog.focus();
    return;
  }
  const first = focusable[0];
  const last = focusable[focusable.length - 1];
  if (!dialog.contains(document.activeElement)) {
    event.preventDefault();
    first.focus();
  } else if (event.shiftKey && document.activeElement === first) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault();
    first.focus();
  }
}

function makeButton(text, kind) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = `modal-btn ${kind || ""}`.trim();
  button.textContent = text;
  return button;
}

function mountOverlay(overlay) {
  document.body.append(overlay);
  requestAnimationFrame(() => overlay.classList.add("visible"));
}

function removeOverlay(overlay) {
  overlay.classList.remove("visible");
  window.setTimeout(() => overlay.remove(), 200);
}

function buildShell(title) {
  const overlay = document.createElement("div");
  overlay.className = "modal-overlay";

  const dialog = document.createElement("div");
  dialog.className = "modal";
  dialog.setAttribute("role", "dialog");
  dialog.setAttribute("aria-modal", "true");
  dialog.tabIndex = -1;

  if (title) {
    const heading = document.createElement("h2");
    heading.className = "modal-title";
    heading.textContent = title;
    heading.id = `modal-title-${++titleSeq}`;
    dialog.setAttribute("aria-labelledby", heading.id);
    dialog.append(heading);
  } else {
    dialog.setAttribute("aria-label", "对话框");
  }
  overlay.append(dialog);
  return { overlay, dialog };
}

/* 确认框：返回 Promise<boolean>。 */
export function confirmModal({
  title,
  message = "",
  confirmText = "确定",
  cancelText = "取消",
  danger = false,
} = {}) {
  return new Promise((resolve) => {
    const { overlay, dialog } = buildShell(title);

    if (message) {
      const p = document.createElement("p");
      p.className = "modal-message";
      p.textContent = message;
      dialog.append(p);
    }

    const actions = document.createElement("div");
    actions.className = "modal-actions";
    const cancel = makeButton(cancelText, "ghost");
    const ok = makeButton(confirmText, danger ? "danger" : "primary");
    actions.append(cancel, ok);
    dialog.append(actions);

    const previousFocus = document.activeElement;
    const close = (value) => {
      document.removeEventListener("keydown", onKey);
      removeOverlay(overlay);
      previousFocus?.focus?.();
      resolve(value);
    };
    const onKey = (event) => {
      if (event.key === "Escape") {
        close(false);
      } else if (event.key === "Enter") {
        // 焦点在按钮上时交给按钮自己的 click，避免在「取消」上按回车却确认了。
        if (document.activeElement?.tagName === "BUTTON") {
          return;
        }
        event.preventDefault();
        close(true);
      } else if (event.key === "Tab") {
        trapTabKey(dialog, event);
      }
    };

    cancel.addEventListener("click", () => close(false));
    ok.addEventListener("click", () => close(true));
    overlay.addEventListener("mousedown", (event) => {
      if (event.target === overlay) {
        close(false);
      }
    });
    document.addEventListener("keydown", onKey);

    mountOverlay(overlay);
    // 危险操作的默认焦点放在「取消」上，避免一按 Enter 就把会话删掉。
    (danger ? cancel : ok).focus();
  });
}

/* 表单弹窗：返回 Promise<values|null>。onSubmit 抛错时错误显示在弹窗内并保持打开。 */
export function formModal({
  title,
  fields = [],
  submitText = "确定",
  cancelText = "取消",
  onSubmit,
} = {}) {
  return new Promise((resolve) => {
    const { overlay, dialog } = buildShell(title);

    const form = document.createElement("form");
    form.className = "modal-form";
    form.autocomplete = "off";

    const inputs = new Map();
    let firstInput = null;
    for (const field of fields) {
      const label = document.createElement("label");
      label.className = "modal-field";
      const caption = document.createElement("span");
      caption.textContent = field.label || field.name;
      const input = document.createElement(field.multiline ? "textarea" : "input");
      input.className = "modal-input";
      if (!field.multiline) {
        input.type = field.type || "text";
      } else {
        input.rows = 4;
      }
      input.value = field.value || "";
      input.placeholder = field.placeholder || "";
      input.spellcheck = false;
      if (field.name) {
        input.name = field.name;
      }
      label.append(caption, input);
      form.append(label);
      inputs.set(field.name, input);
      if (!firstInput) {
        firstInput = input;
      }
    }

    const error = document.createElement("p");
    error.className = "modal-error";
    error.hidden = true;

    const actions = document.createElement("div");
    actions.className = "modal-actions";
    const cancel = makeButton(cancelText, "ghost");
    const ok = makeButton(submitText, "primary");
    ok.type = "submit";
    actions.append(cancel, ok);

    form.append(error, actions);
    dialog.append(form);

    let submitting = false;
    const showError = (text) => {
      error.textContent = text;
      error.hidden = false;
    };
    const previousFocus = document.activeElement;
    const close = (value) => {
      document.removeEventListener("keydown", onKey);
      removeOverlay(overlay);
      previousFocus?.focus?.();
      resolve(value);
    };
    const onKey = (event) => {
      if (event.key === "Escape") {
        close(null);
      } else if (event.key === "Tab") {
        trapTabKey(dialog, event);
      }
    };

    cancel.addEventListener("click", () => close(null));
    overlay.addEventListener("mousedown", (event) => {
      if (event.target === overlay) {
        close(null);
      }
    });
    document.addEventListener("keydown", onKey);

    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (submitting) {
        return;
      }
      const values = {};
      for (const [name, input] of inputs) {
        values[name] = input.value.trim();
      }
      for (const field of fields) {
        if (field.required && !values[field.name]) {
          showError(`${field.label || field.name}不能为空`);
          inputs.get(field.name)?.focus();
          return;
        }
      }
      error.hidden = true;
      submitting = true;
      ok.disabled = true;
      ok.textContent = "处理中…";
      try {
        await onSubmit?.(values);
        close(values);
      } catch (err) {
        showError(err?.message || "操作失败，请重试");
        submitting = false;
        ok.disabled = false;
        ok.textContent = submitText;
      }
    });

    mountOverlay(overlay);
    firstInput?.focus();
    firstInput?.select();
  });
}
