/* 「新建工作区」弹窗：内置目录浏览器，免去手动输入绝对路径。
 *
 * 后端提供 ``GET /fs/directories?path=...`` 列出子目录（见 interfaces/web/app.py），
 * 这里只负责交互：向上导航、进入子目录、快速跳到常用根、手动输入路径；并让用户
 * 可选填工作区名称。``onSubmit`` 抛错时在弹窗内展示错误并保持打开。
 */

import { api } from "../core/api.js";
import { escapeHtml } from "../core/utils.js";
import { trapTabKey } from "./modal.js";

const FOLDER_ICON =
  '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
  'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">' +
  '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/>' +
  "</svg>";

const UP_ICON =
  '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
  'stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
  '<path d="M12 19V5M5 12l7-7 7 7"/></svg>';

function makeButton(text, kind, type = "button") {
  const button = document.createElement("button");
  button.type = type;
  button.className = `modal-btn ${kind || ""}`.trim();
  button.textContent = text;
  return button;
}

function basename(path) {
  const parts = String(path || "")
    .split(/[\\/]+/)
    .filter(Boolean);
  return parts.length ? parts[parts.length - 1] : "工作区";
}

/* 打开「新建工作区」弹窗。返回 Promise<{root, name}|null>。 */
export function workspaceFormModal({ onSubmit } = {}) {
  return new Promise((resolve) => {
    const overlay = document.createElement("div");
    overlay.className = "modal-overlay";

    const dialog = document.createElement("div");
    dialog.className = "modal modal-browser";
    dialog.setAttribute("role", "dialog");
    dialog.setAttribute("aria-modal", "true");
    dialog.setAttribute("aria-labelledby", "workspace-modal-title");
    dialog.tabIndex = -1;

    const heading = document.createElement("h2");
    heading.className = "modal-title";
    heading.id = "workspace-modal-title";
    heading.textContent = "新建工作区";

    const form = document.createElement("form");
    form.className = "modal-form";
    form.autocomplete = "off";

    // 路径栏：上一级 + 可编辑路径 + 转到
    const pathbar = document.createElement("div");
    pathbar.className = "browser-pathbar";
    const up = makeButton("", "ghost");
    up.classList.add("browser-up");
    up.innerHTML = UP_ICON;
    up.title = "上一级";
    up.setAttribute("aria-label", "上一级");
    up.disabled = true;
    const pathInput = document.createElement("input");
    pathInput.className = "modal-input browser-path-input";
    pathInput.type = "text";
    pathInput.spellcheck = false;
    pathInput.placeholder = "输入目录路径后回车";
    const go = makeButton("转到", "ghost");
    go.classList.add("browser-go");
    pathbar.append(up, pathInput, go);

    // 主体：快速位置 + 目录列表
    const body = document.createElement("div");
    body.className = "browser-body";
    const side = document.createElement("div");
    side.className = "browser-side";
    const sideTitle = document.createElement("span");
    sideTitle.className = "browser-side-title";
    sideTitle.textContent = "快速位置";
    const roots = document.createElement("div");
    roots.className = "browser-roots";
    side.append(sideTitle, roots);
    const main = document.createElement("div");
    main.className = "browser-main";
    const list = document.createElement("div");
    list.className = "browser-list";
    main.append(list);
    body.append(side, main);

    // 名称
    const nameField = document.createElement("label");
    nameField.className = "modal-field";
    const nameCaption = document.createElement("span");
    nameCaption.textContent = "工作区名称（留空则用目录名）";
    const nameInput = document.createElement("input");
    nameInput.className = "modal-input browser-name";
    nameInput.type = "text";
    nameField.append(nameCaption, nameInput);

    const error = document.createElement("p");
    error.className = "modal-error";
    error.hidden = true;

    const actions = document.createElement("div");
    actions.className = "modal-actions";
    const cancel = makeButton("取消", "ghost");
    const ok = makeButton("创建", "primary", "submit");
    actions.append(cancel, ok);

    form.append(pathbar, body, nameField, error, actions);
    dialog.append(heading, form);
    overlay.append(dialog);

    let currentPath = null;
    let currentParent = null;
    let submitting = false;

    const showError = (text) => {
      error.textContent = text;
      error.hidden = false;
    };
    const clearError = () => {
      error.textContent = "";
      error.hidden = true;
    };

    const previousFocus = document.activeElement;
    const close = (value) => {
      document.removeEventListener("keydown", onKey);
      overlay.classList.remove("visible");
      window.setTimeout(() => overlay.remove(), 200);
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

    function renderRoots(items) {
      roots.innerHTML = "";
      for (const item of items) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "browser-root";
        btn.innerHTML = `${FOLDER_ICON}<span>${escapeHtml(item.name)}</span>`;
        btn.title = item.path;
        btn.addEventListener("click", () => load(item.path));
        roots.append(btn);
      }
    }

    function renderEntries(items, truncated) {
      list.innerHTML = "";
      if (!items.length) {
        const empty = document.createElement("div");
        empty.className = "browser-hint";
        empty.textContent = "该目录下没有子目录";
        list.append(empty);
      }
      for (const item of items) {
        const row = document.createElement("button");
        row.type = "button";
        row.className = "browser-item";
        row.innerHTML = `${FOLDER_ICON}<span>${escapeHtml(item.name)}</span>`;
        row.title = item.path;
        row.addEventListener("click", () => load(item.path));
        list.append(row);
      }
      if (truncated) {
        const more = document.createElement("div");
        more.className = "browser-hint";
        more.textContent = "仅显示前 500 个子目录，可直接输入更具体的路径";
        list.append(more);
      }
      list.scrollTop = 0;
    }

    async function load(path) {
      list.innerHTML = "";
      const loading = document.createElement("div");
      loading.className = "browser-hint";
      loading.textContent = "加载中…";
      list.append(loading);

      let data;
      try {
        const query = path ? `?path=${encodeURIComponent(path)}` : "";
        const response = await api(`/fs/directories${query}`);
        data = await response.json();
      } catch (err) {
        list.innerHTML = "";
        const hint = document.createElement("div");
        hint.className = "browser-hint error";
        hint.textContent = err?.message || "无法读取目录";
        list.append(hint);
        return;
      }

      currentPath = data.path;
      currentParent = data.parent || null;
      pathInput.value = data.path;
      up.disabled = !currentParent;
      nameInput.placeholder = `默认：${basename(data.path)}`;
      clearError();
      renderRoots(data.roots || []);
      renderEntries(data.entries || [], data.truncated);
    }

    up.addEventListener("click", () => {
      if (currentParent) {
        load(currentParent);
      }
    });
    go.addEventListener("click", () => {
      const value = pathInput.value.trim();
      if (value) {
        load(value);
      }
    });
    pathInput.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        const value = pathInput.value.trim();
        if (value) {
          load(value);
        }
      }
    });

    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (submitting) {
        return;
      }
      if (!currentPath) {
        showError("请先选择目录");
        return;
      }
      const name = nameInput.value.trim();
      clearError();
      submitting = true;
      ok.disabled = true;
      ok.textContent = "创建中…";
      try {
        await onSubmit?.({ root: currentPath, name });
        close({ root: currentPath, name });
      } catch (err) {
        showError(err?.message || "创建失败，请重试");
        submitting = false;
        ok.disabled = false;
        ok.textContent = "创建";
      }
    });

    cancel.addEventListener("click", () => close(null));
    overlay.addEventListener("mousedown", (event) => {
      if (event.target === overlay) {
        close(null);
      }
    });
    document.addEventListener("keydown", onKey);

    document.body.append(overlay);
    requestAnimationFrame(() => overlay.classList.add("visible"));
    pathInput.focus();
    load();
  });
}
