/* 事件绑定：把 DOM 事件转交给对应模块。 */

import { els } from "../core/dom.js";
import { STORAGE_KEYS } from "../core/config.js";
import { isSubmitKey, normalizeSendMode } from "../core/sendMode.js";
import { state, isStreaming } from "../core/state.js";
import { readStorage } from "../core/storage.js";
import { compactContext } from "../chat/commands.js";
import { newChat, promptAndCreateWorkspace, setSessionQuery } from "../chat/session.js";
import {
  abortStreaming,
  editLastUserMessage,
  lastUserMessageText,
  regenerateLastAnswer,
  sendMessage,
} from "../chat/stream.js";
import { addFromClipboard, getPending, initAttachments } from "./attachments.js";
import { copyCode, copySessionId } from "./clipboard.js";
import { autoResize, usePrompt } from "./composer.js";
import { formModal } from "./modal.js";
import { cancelQueue } from "./queue.js";
import { bindJumpButton } from "./scroll.js";
import { closeSidebar, openSidebar } from "./sidebar.js";
import {
  handleSlashKey,
  initSlashMenu,
  updateSlashMenu,
} from "./slash.js";
import { toggleTheme } from "./theme.js";

async function promptEditLastUserMessage() {
  const text = lastUserMessageText();
  if (text === null) {
    return;
  }
  const values = await formModal({
    title: "编辑后重发",
    submitText: "重新发送",
    fields: [
      {
        name: "message",
        label: "消息内容",
        value: text,
        multiline: true,
        required: true,
      },
    ],
  });
  if (values) {
    await editLastUserMessage(values.message);
  }
}

export function bindEvents() {
  initSlashMenu();
  initAttachments();

  els.sessionSearch?.addEventListener("input", () => {
    setSessionQuery(els.sessionSearch.value);
  });
  els.sessionSearch?.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && els.sessionSearch.value) {
      // 先清空搜索词，别让 Esc 顺势把移动端侧栏也关了。
      event.stopPropagation();
      els.sessionSearch.value = "";
      setSessionQuery("");
    }
  });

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
    const regenerate = event.target.closest("[data-regenerate]");
    if (regenerate) {
      event.preventDefault();
      regenerateLastAnswer();
      return;
    }
    const editLast = event.target.closest("[data-edit-last]");
    if (editLast) {
      event.preventDefault();
      promptEditLastUserMessage();
      return;
    }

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
