/* 工具调用卡片：创建、更新、失败判定与输出格式化。 */

import { formatBytes, formatDuration, formatJson } from "../core/utils.js";

const TOOL_GLYPHS = {
  bash: "❯_",
  read_file: "▤",
  write_file: "✎",
  edit_file: "✎",
  list_dir: "▤",
  glob: "⌕",
  grep: "⌕",
  echo: "↺",
};

export function createToolCard(call, result) {
  const card = document.createElement("details");
  card.className = "tool-call is-running";
  card.open = true;
  card.dataset.toolId = call.id || "";
  card.innerHTML = `
    <summary class="tool-head">
      <span class="tool-glyph" aria-hidden="true"></span>
      <span class="tool-name"></span>
      <span class="tool-elapsed" hidden></span>
      <span class="tool-state">运行中</span>
      <svg class="tool-chevron" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6" /></svg>
    </summary>
    <div class="tool-body">
      <div class="tool-section">
        <div class="tool-label-row"><span class="tool-label">参数</span></div>
        <pre class="tool-params"></pre>
      </div>
      <div class="tool-section tool-result" hidden>
        <div class="tool-label-row">
          <span class="tool-label">输出</span>
          <span class="tool-output-meta"></span>
          <button class="copy-button" type="button" data-copy>复制</button>
        </div>
        <pre class="tool-output"></pre>
      </div>
    </div>`;

  const name = call.tool_name || "unknown";
  card.querySelector(".tool-glyph").textContent = TOOL_GLYPHS[name] || "•";
  card.querySelector(".tool-name").textContent = name;
  const params = call.params || {};
  card.querySelector(".tool-params").textContent =
    Object.keys(params).length > 0 ? formatJson(params) : "（无参数）";

  if (result !== undefined) {
    updateToolCard(card, result);
  }
  return card;
}

export function updateToolCard(card, content) {
  const raw = typeof content === "string" ? content : formatJson(content);
  const text = formatToolOutput(raw);
  const failed = isToolFailure(raw);

  card.classList.remove("is-running", "is-missing");
  card.classList.toggle("is-error", failed);

  const state = card.querySelector(".tool-state");
  state.textContent = failed ? "失败" : "完成";

  const elapsedEl = card.querySelector(".tool-elapsed");
  const started = Number(card.dataset.started);
  if (Number.isFinite(started) && started > 0) {
    elapsedEl.hidden = false;
    elapsedEl.textContent = formatDuration(performance.now() - started);
  }

  const resultEl = card.querySelector(".tool-result");
  resultEl.hidden = false;
  resultEl.querySelector(".tool-output").textContent = text || "（无输出）";

  const lines = text ? text.split("\n").length : 0;
  const bytes = new Blob([text || ""]).size;
  resultEl.querySelector(".tool-output-meta").textContent = lines
    ? `${lines} 行 · ${formatBytes(bytes)}`
    : "无输出";

  // 长输出默认折叠，避免一条工具结果撑满整屏。
  if (text.length > 1400 || lines > 30) {
    card.open = false;
  }
}

function formatToolOutput(text) {
  const trimmed = String(text ?? "").trim();
  if (
    (trimmed.startsWith("{") && trimmed.endsWith("}")) ||
    (trimmed.startsWith("[") && trimmed.endsWith("]"))
  ) {
    try {
      return JSON.stringify(JSON.parse(trimmed), null, 2);
    } catch (_) {
      // Not JSON: fall through to the raw output.
    }
  }
  return String(text ?? "");
}

function isToolFailure(text) {
  if (
    /^Tool '.*' failed:/.test(text) ||
    /^Unknown tool:/.test(text) ||
    /^invalid JSON arguments:/.test(text)
  ) {
    return true;
  }
  const exit = text.match(/\[exit code: (-?\d+)\]/);
  return Boolean(exit && Number(exit[1]) !== 0);
}
