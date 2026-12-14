/* 斜杠命令的执行：压缩、查看用量、重置与帮助。 */

import { api } from "../core/api.js";
import { els } from "../core/dom.js";
import { SLASH_COMMANDS, parseSlashCommand } from "../core/slash.js";
import { state, isStreaming } from "../core/state.js";
import { formatTokens } from "../core/utils.js";
import { renderHistory } from "./history.js";
import { appendAssistantStatic } from "./messages.js";
import { resetSession } from "./session.js";
import { refreshContextUsage, renderContextUsage } from "../ui/context.js";
import { scrollToBottom } from "../ui/scroll.js";
import { announce } from "../ui/status.js";
import { setChatTitle } from "../ui/title.js";
import { toast } from "../ui/toast.js";

export async function handleSlashCommand(text) {
  const command = parseSlashCommand(text);
  if (!command) {
    return false;
  }
  if (isStreaming(state.sessionId)) {
    toast("生成过程中无法执行命令", "error");
    return true;
  }
  if (!state.sessionId) {
    toast("会话尚未就绪，请稍后再试", "error");
    return true;
  }

  switch (command.name) {
    case "compact":
      await compactContext();
      break;
    case "context":
      await showContext();
      break;
    case "reset":
      await resetSession();
      break;
    case "help":
      showHelp();
      break;
    default:
      toast(`未知命令：/${command.name}。输入 /help 查看可用命令`, "error");
  }
  return true;
}

export async function compactContext() {
  if (!state.sessionId || isStreaming(state.sessionId)) {
    return;
  }

  toast("正在压缩上下文…");
  try {
    const response = await api(
      `/sessions/${encodeURIComponent(state.sessionId)}/compact`,
      { method: "POST" },
    );
    const data = await response.json();
    renderContextUsage(data.after);

    if (!data.compacted) {
      toast(`上下文还不需要压缩（共 ${data.kept_turns} 轮）`);
      return;
    }

    const previousTitle = els.chatTitle.textContent;
    renderHistory(data.messages);
    // renderHistory 会重置标题；压缩不应让对话标题变成最近的某条消息。
    if (previousTitle && previousTitle !== "新对话") {
      setChatTitle(previousTitle);
    }
    const saved = Math.max(0, data.before.tokens - data.after.tokens);
    toast(
      `已压缩 ${data.summarized_turns} 轮对话，约节省 ${formatTokens(
        saved,
      )} tokens`,
    );
    announce("上下文已压缩");
  } catch (error) {
    toast(`压缩失败：${error.message}`, "error");
  }
}

async function showContext() {
  const usage = await refreshContextUsage();
  if (!usage) {
    toast("无法获取上下文用量", "error");
    return;
  }
  const text =
    `上下文约 ${formatTokens(usage.tokens)} / ${formatTokens(
      usage.limit,
    )} tokens（${Number(usage.percent).toFixed(1)}%）`;
  toast(text);
  announce(text);
}

function showHelp() {
  const lines = SLASH_COMMANDS.map(
    (command) => `- \`${command.usage}\` — ${command.description}`,
  );
  appendAssistantStatic(`**可用命令**\n\n${lines.join("\n")}`);
  scrollToBottom();
  announce("已显示可用命令");
}
