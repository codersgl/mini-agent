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
import {
  addFiles,
  addFromClipboard,
  getPending,
  initAttachments,
} from "./attachments.js";
import { copyCode, copySessionId } from "./clipboard.js";
import { autoResize, usePrompt } from "./composer.js";
import {
  closeMentionMenu,
  handleMentionKey,
  initMentionMenu,
  updateMentionMenu,
} from "./mention.js";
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
import { toast } from "./toast.js";

async function acceptImageFiles(files) {
  if (!files.length) {
    return;
  }
  if (isStreaming(state.sessionId)) {
    toast("正在生成回复，暂不能追加图片", "info");
    return;
  }
  await addFiles(files);
}

function hasFileDrag(event) {
  return Array.from(event.dataTransfer?.types || []).includes("Files");
}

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
  initMentionMenu();
  initAttachments();

  els.attachImage?.addEventListener("click", () => els.imageInput?.click());
  els.imageInput?.addEventListener("change", async () => {
    const files = Array.from(els.imageInput.files || []);
    els.imageInput.value = "";
    await acceptImageFiles(files);
  });
  document.addEventListener("dragover", (event) => {
    if (!hasFileDrag(event)) {
      return;
    }
    event.preventDefault();
    if (event.dataTransfer) {
      event.dataTransfer.dropEffect = "copy";
    }
    els.composerWrap?.classList.add("is-dragging");
  });
  document.addEventListener("dragleave", (event) => {
    if (!event.relatedTarget) {
      els.composerWrap?.classList.remove("is-dragging");
    }
  });
  document.addEventListener("drop", async (event) => {
    if (!hasFileDrag(event)) {
      return;
    }
    event.preventDefault();
    els.composerWrap?.classList.remove("is-dragging");
    await acceptImageFiles(Array.from(event.dataTransfer?.files || []));
  });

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
    closeMentionMenu();
    sendMessage(els.input.value, { attachments: getPending() });
  });

  els.input.addEventListener("paste", (event) => {
    addFromClipboard(event, { disabled: isStreaming(state.sessionId) });
  });

  els.input.addEventListener("keydown", (event) => {
    if (handleSlashKey(event)) {
      return;
    }
    if (handleMentionKey(event)) {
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
    updateMentionMenu();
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
