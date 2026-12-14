/* 斜杠命令菜单：输入 / 时展示可用命令，支持键盘选择。 */

import { matchSlashCommands } from "../core/slash.js";
import { els } from "../core/dom.js";
import { state, isStreaming } from "../core/state.js";
import { autoResize } from "./composer.js";

let matches = [];
let activeIndex = 0;

export function initSlashMenu() {
  els.slashMenu.addEventListener("mousedown", (event) => {
    // 保持输入框焦点，避免 click 前菜单被 blur 收起。
    event.preventDefault();
  });

  els.slashMenu.addEventListener("click", (event) => {
    const item = event.target.closest("[data-command-index]");
    if (item) {
      selectSlashCommand(Number(item.dataset.commandIndex));
    }
  });

  document.addEventListener("click", (event) => {
    if (
      !els.slashMenu.hidden &&
      !els.slashMenu.contains(event.target) &&
      event.target !== els.input
    ) {
      closeSlashMenu();
    }
  });
}

export function updateSlashMenu() {
  const text = els.input.value;
  if (isStreaming(state.sessionId) || !text.startsWith("/") || /\s/.test(text)) {
    closeSlashMenu();
    return;
  }

  const wasOpen = !els.slashMenu.hidden;
  matches = matchSlashCommands(text.slice(1));
  if (matches.length === 0) {
    closeSlashMenu();
    return;
  }

  activeIndex = wasOpen ? Math.min(activeIndex, matches.length - 1) : 0;
  els.slashMenu.replaceChildren(
    ...matches.map((command, index) => createItem(command, index)),
  );
  els.slashMenu.hidden = false;
}

export function closeSlashMenu() {
  els.slashMenu.hidden = true;
  els.slashMenu.replaceChildren();
  matches = [];
  activeIndex = 0;
}

export function isSlashMenuOpen() {
  return !els.slashMenu.hidden;
}

/* 返回 true 表示按键已由菜单消费，调用方不要再处理。 */
export function handleSlashKey(event) {
  if (!isSlashMenuOpen()) {
    return false;
  }
  if (event.key === "ArrowDown" || event.key === "ArrowUp") {
    event.preventDefault();
    moveSelection(event.key === "ArrowDown" ? 1 : -1);
    return true;
  }
  if (event.key === "Enter" || event.key === "Tab") {
    event.preventDefault();
    selectSlashCommand(activeIndex);
    return true;
  }
  if (event.key === "Escape") {
    event.preventDefault();
    closeSlashMenu();
    return true;
  }
  return false;
}

function createItem(command, index) {
  const item = document.createElement("button");
  item.className = "slash-item";
  item.type = "button";
  item.role = "option";
  item.dataset.commandIndex = String(index);
  item.setAttribute("aria-selected", index === activeIndex ? "true" : "false");
  if (index === activeIndex) {
    item.classList.add("is-active");
  }

  const name = document.createElement("code");
  name.textContent = command.usage;
  const description = document.createElement("span");
  description.textContent = command.description;

  item.append(name, description);
  return item;
}

function moveSelection(delta) {
  if (matches.length === 0) {
    return;
  }
  activeIndex = (activeIndex + delta + matches.length) % matches.length;
  for (const item of els.slashMenu.querySelectorAll("[data-command-index]")) {
    const index = Number(item.dataset.commandIndex);
    const selected = index === activeIndex;
    item.classList.toggle("is-active", selected);
    item.setAttribute("aria-selected", selected ? "true" : "false");
  }
  els.slashMenu
    .querySelector(".slash-item.is-active")
    ?.scrollIntoView({ block: "nearest" });
}

function selectSlashCommand(index) {
  const command = matches[index];
  if (!command) {
    return;
  }
  els.input.value = command.usage;
  closeSlashMenu();
  autoResize();
  els.input.focus();
}
