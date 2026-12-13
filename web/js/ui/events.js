/* 事件绑定：把 DOM 事件转交给对应模块。 */

import { els } from "../core/dom.js";
import { state } from "../core/state.js";
import { compactContext } from "../chat/commands.js";
import { resetSession, newChat } from "../chat/session.js";
import { sendMessage, abortStreaming } from "../chat/stream.js";
import { copyCode, copySessionId } from "./clipboard.js";
import { autoResize, usePrompt } from "./composer.js";
import { cancelQueue } from "./queue.js";
import { bindJumpButton } from "./scroll.js";
import { closeSidebar, openSidebar } from "./sidebar.js";
import {
  handleSlashKey,
  initSlashMenu,
  updateSlashMenu,
} from "./slash.js";
import { armReset, disarmReset, isResetArmed } from "./status.js";
import { applyTheme } from "./theme.js";

export function bindEvents() {
  initSlashMenu();

  els.composer.addEventListener("submit", (event) => {
    event.preventDefault();
    sendMessage(els.input.value);
  });

  els.input.addEventListener("keydown", (event) => {
    if (handleSlashKey(event)) {
      return;
    }
    if (
      event.key === "Enter" &&
      !event.shiftKey &&
      !event.isComposing &&
      event.keyCode !== 229
    ) {
      event.preventDefault();
      els.composer.requestSubmit();
    }
  });

  els.input.addEventListener("input", () => {
    autoResize();
    updateSlashMenu();
  });

  els.newChat.addEventListener("click", newChat);
  els.resetChat.addEventListener("click", () => {
    if (isResetArmed()) {
      disarmReset();
      resetSession();
    } else {
      armReset();
    }
  });
  els.copySession.addEventListener("click", copySessionId);
  els.stop.addEventListener("click", abortStreaming);
  els.compactChat.addEventListener("click", compactContext);
  els.queueCancel.addEventListener("click", cancelQueue);
  bindJumpButton();

  els.themeToggle.addEventListener("click", () => {
    const current = document.documentElement.dataset.theme;
    applyTheme(current === "dark" ? "light" : "dark");
  });

  els.menuToggle.addEventListener("click", () => {
    if (els.sidebar.classList.contains("open")) {
      closeSidebar();
    } else {
      openSidebar();
    }
  });

  els.scrim.addEventListener("click", closeSidebar);

  document.addEventListener("click", (event) => {
    const prompt = event.target.closest("[data-prompt]");
    if (prompt) {
      event.preventDefault();
      usePrompt(prompt.dataset.prompt || "");
      return;
    }

    const copyButton = event.target.closest("[data-copy]");
    if (copyButton) {
      event.preventDefault();
      const code = copyButton.closest(".code-block")?.querySelector("code");
      if (code) {
        copyCode(code, copyButton);
        return;
      }
      const output = copyButton
        .closest(".tool-result")
        ?.querySelector(".tool-output");
      if (output) {
        copyCode(output, copyButton);
      }
    }
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      closeSidebar();
      disarmReset();
    }
    const target = event.target;
    const typing =
      target instanceof HTMLElement &&
      (target.matches("input, textarea") || target.isContentEditable);
    if (
      (event.metaKey || event.ctrlKey) &&
      event.key.toLowerCase() === "k" &&
      !typing &&
      !state.streaming
    ) {
      event.preventDefault();
      newChat();
    }
  });

  window.addEventListener("resize", () => {
    if (window.innerWidth > 820) {
      closeSidebar();
    }
  });

  // 新对话按钮右侧的快捷键提示，按平台显示。
  const platform =
    navigator.userAgentData?.platform || navigator.platform || "";
  els.newChatKey.textContent = /mac|iphone|ipad/i.test(platform)
    ? "⌘K"
    : "Ctrl K";
}
