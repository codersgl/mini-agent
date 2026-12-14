/* 上下文用量：进度条、文字与悬停说明。 */

import { api } from "../core/api.js";
import { els } from "../core/dom.js";
import { state } from "../core/state.js";
import { formatTokens } from "../core/utils.js";

/* 各会话已知的最近一次用量，切换会话时用来回显，避免请求被生成锁阻塞。 */
const usageBySession = new Map();
const MAX_USAGE_SESSIONS = 200;

export function renderContextUsage(usage) {
  if (!usage || typeof usage !== "object") {
    return;
  }
  const tokens = Number(usage.tokens) || 0;
  const limit = Number(usage.limit) || 0;
  const percent = Number.isFinite(Number(usage.percent))
    ? Number(usage.percent)
    : limit > 0
      ? Math.min(100, (tokens / limit) * 100)
      : 0;

  const ratio = limit > 0 ? Math.min(1, tokens / limit) : 0;
  els.contextFill.style.width = `${(ratio * 100).toFixed(2)}%`;
  els.contextMeter.classList.toggle("is-warn", percent >= 70);
  els.contextMeter.classList.toggle("is-danger", percent >= 90);

  els.contextLabel.textContent =
    limit > 0
      ? `${formatTokens(tokens)} / ${formatTokens(limit)}`
      : formatTokens(tokens);

  els.contextTrack.setAttribute("aria-valuenow", percent.toFixed(0));
  els.contextTrack.setAttribute("aria-valuetext", `已使用约 ${percent.toFixed(0)}%`);
  els.contextMeter.title =
    limit > 0
      ? `上下文约 ${formatTokens(tokens)} tokens（上限 ${formatTokens(
          limit,
        )}，已用 ${percent.toFixed(1)}%）`
      : `上下文约 ${formatTokens(tokens)} tokens`;
}

/* 记住某会话的用量（不立即渲染）。按 Map 插入顺序做有上限的 LRU。 */
export function rememberContextUsage(sessionId, usage) {
  if (!sessionId || !usage || typeof usage !== "object") {
    return;
  }
  usageBySession.delete(sessionId);
  usageBySession.set(sessionId, usage);
  while (usageBySession.size > MAX_USAGE_SESSIONS) {
    usageBySession.delete(usageBySession.keys().next().value);
  }
}

/* 切换到某会话时回显它已知的用量；没有记录则归零。 */
export function showContextFor(sessionId) {
  const usage = sessionId ? usageBySession.get(sessionId) : null;
  renderContextUsage(usage ?? { tokens: 0, limit: 0, percent: 0 });
}

/* 从服务端拉取用量；只有仍在查看该会话时才渲染。 */
export async function refreshContextUsage(sessionId = state.sessionId) {
  if (!sessionId) {
    return null;
  }
  try {
    const response = await api(
      `/sessions/${encodeURIComponent(sessionId)}/context`,
    );
    const usage = await response.json();
    rememberContextUsage(sessionId, usage);
    if (sessionId === state.sessionId) {
      renderContextUsage(usage);
    }
    return usage;
  } catch (error) {
    console.debug("无法获取上下文用量", error);
    return null;
  }
}
