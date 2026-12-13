/* 上下文用量：进度条、文字与悬停说明。 */

import { api } from "../core/api.js";
import { els } from "../core/dom.js";
import { state } from "../core/state.js";
import { formatTokens } from "../core/utils.js";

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

/* 从服务端拉取用量；失败时保持当前显示并返回 null。 */
export async function refreshContextUsage() {
  if (!state.sessionId) {
    return null;
  }
  try {
    const response = await api(
      `/sessions/${encodeURIComponent(state.sessionId)}/context`,
    );
    const usage = await response.json();
    renderContextUsage(usage);
    return usage;
  } catch (error) {
    console.debug("无法获取上下文用量", error);
    return null;
  }
}
