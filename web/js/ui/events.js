/* 事件绑定：把 DOM 事件转交给对应模块。 */

import { els } from "../core/dom.js";
import { STORAGE_KEYS } from "../core/config.js";
import { isSubmitKey, normalizeSendMode } from "../core/sendMode.js";
import { state, isStreaming } from "../core/state.js";
import { readStorage } from "../core/storage.js";
import { compactContext } from "../chat/commands.js";
import { newChat, promptAndCreateWorkspace } from "../chat/session.js";
import { sendMessage, abortStreaming } from "../chat/stream.js";
import { addFromClipboard, getPending, initAttachments } from "./attachments.js";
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
import { toggleTheme } from "./theme.js";

export function bindEvents() {
  initSlashMenu();
  initAttachments();

  els.composer.addEventListener("submit", (event) => {
    event.preventDefault();
    sendMessage(els.input.value, { attachments: getPending() });
  });

  els.input.addEventListener("paste", (event) => {
    addFromClipboard(event, { disabled: isStreaming(state.sessionId) });
  });

  els.input.addEventListener("keydown", (event) => {
    if (handleSlashKey(event)) {
      return;
    }
    const sendMode = normalizeSendMode(readStorage(STORAGE_KEYS.sendMode));
    if (isSubmitKey(event, sendMode)) {
      event.preventDefault();
      els.composer.requestSubmit();
    }
  });

  els.input.addEventListener("input", () => {
    autoResize();
    updateSlashMenu();
  });

  els.newChat.addEventListener("click", newChat);
  if (els.newWorkspace) {
    els.newWorkspace.addEventListener("click", promptAndCreateWorkspace);
  }
  els.copySession.addEventListener("click", copySessionId);
  els.stop.addEventListener("click", abortStreaming);
  els.compactChat.addEventListener("click", compactContext);
  els.queueCancel.addEventListener("click", cancelQueue);
  bindJumpButton();

  els.themeToggle.addEventListener("click", toggleTheme);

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
    }
    const target = event.target;
    const typing =
      target instanceof HTMLElement &&
      (target.matches("input, textarea") || target.isContentEditable);
    if (
      (event.metaKey || event.ctrlKey) &&
      event.key.toLowerCase() === "k" &&
      !typing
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
