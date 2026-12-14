/* 思考强度设置：自定义下拉，本地记住选择，并在会话就绪后下发给服务端。 */

import { api } from "../core/api.js";
import { REASONING_OPTIONS, STORAGE_KEYS } from "../core/config.js";
import { els } from "../core/dom.js";
import { state } from "../core/state.js";
import { readStorage, writeStorage } from "../core/storage.js";
import { toast } from "./toast.js";

function labelFor(value) {
  const option = REASONING_OPTIONS.find((item) => item.value === value);
  return (option ?? REASONING_OPTIONS[0]).label;
}

export function initReasoning() {
  els.reasoningMenu.replaceChildren(
    ...REASONING_OPTIONS.map((option) => createOption(option)),
  );
  applyValue(readStorage(STORAGE_KEYS.reasoning) ?? "");

  els.reasoning.addEventListener("click", (event) => {
    event.stopPropagation();
    if (els.reasoning.disabled) {
      return;
    }
    toggleMenu();
  });

  els.reasoningMenu.addEventListener("click", (event) => {
    const item = event.target.closest("[data-value]");
    if (item) {
      selectValue(item.dataset.value);
    }
  });

  document.addEventListener("click", (event) => {
    if (!els.reasoningMenu.hidden && !els.reasoningControl.contains(event.target)) {
      closeMenu();
    }
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !els.reasoningMenu.hidden) {
      closeMenu();
      els.reasoning.focus();
    }
  });
}

/* 仅把本地记住的选项回显到 UI，不发起请求（用于切换到正在生成的会话，
 * 此时 PATCH settings 会被该会话的生成锁阻塞）。 */
export function showStoredReasoning() {
  applyValue(readStorage(STORAGE_KEYS.reasoning) ?? "");
}

/* 会话切换后把本地选择同步到新建的 Agent。 */
export async function syncReasoning() {
  const stored = readStorage(STORAGE_KEYS.reasoning) ?? "";
  applyValue(stored);
  // 旧版本或手工写入的非法值会落回默认选项，这里以实际值为准。
  await pushReasoning(stored);
}

function createOption(option) {
  const item = document.createElement("button");
  item.type = "button";
  item.className = "reasoning-option";
  item.dataset.value = option.value;
  item.setAttribute("role", "option");

  const label = document.createElement("span");
  label.className = "reasoning-option-label";
  label.textContent = option.label;

  const check = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  check.setAttribute("class", "reasoning-check");
  check.setAttribute("viewBox", "0 0 24 24");
  check.setAttribute("fill", "none");
  check.setAttribute("stroke", "currentColor");
  check.setAttribute("stroke-width", "2.4");
  check.setAttribute("stroke-linecap", "round");
  check.setAttribute("stroke-linejoin", "round");
  check.setAttribute("aria-hidden", "true");
  const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
  path.setAttribute("d", "M5 12.5l4.5 4.5L19 7");
  check.append(path);

  item.append(label, check);
  return item;
}

function applyValue(value) {
  els.reasoningValue.textContent = labelFor(value);
  for (const item of els.reasoningMenu.querySelectorAll("[data-value]")) {
    const active = item.dataset.value === value;
    item.classList.toggle("is-active", active);
    item.setAttribute("aria-selected", active ? "true" : "false");
  }
}

function toggleMenu() {
  if (els.reasoningMenu.hidden) {
    openMenu();
  } else {
    closeMenu();
  }
}

function openMenu() {
  els.reasoningMenu.hidden = false;
  els.reasoningControl.classList.add("open");
  els.reasoning.setAttribute("aria-expanded", "true");
  const active = els.reasoningMenu.querySelector(".reasoning-option.is-active");
  active?.scrollIntoView({ block: "nearest" });
}

function closeMenu() {
  els.reasoningMenu.hidden = true;
  els.reasoningControl.classList.remove("open");
  els.reasoning.setAttribute("aria-expanded", "false");
}

function selectValue(value) {
  setReasoningValue(value);
  closeMenu();
  els.reasoning.focus();
}

/* 读取本地记住的思考强度（空字符串表示模型默认）。 */
export function getStoredReasoningValue() {
  return readStorage(STORAGE_KEYS.reasoning) ?? "";
}

/* 供其它界面（设置弹窗）复用：写入选择、回显并下发到服务端。 */
export function setReasoningValue(value) {
  applyValue(value);
  writeStorage(STORAGE_KEYS.reasoning, value);
  pushReasoning(value);
}

async function pushReasoning(value) {
  if (!state.sessionId) {
    return;
  }
  try {
    const response = await api(
      `/sessions/${encodeURIComponent(state.sessionId)}/settings`,
      {
        method: "PATCH",
        body: JSON.stringify({ reasoning_effort: value || null }),
      },
    );
    const data = await response.json();
    applyValue(data.reasoning_effort ?? "");
  } catch (error) {
    toast(`思考强度设置失败：${error.message}`, "error");
  }
}
