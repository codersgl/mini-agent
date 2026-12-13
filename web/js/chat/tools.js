/* 工具调用卡片：时间线节点 + 摘要行，展开后是参数与输出。 */

import { formatBytes, formatDuration, formatJson } from "../core/utils.js";

const NODE_ICONS = {
  running: '<span class="tool-spinner"></span>',
  done:
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>',
  error:
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round"><path d="M6 6l12 12M18 6L6 18"/></svg>',
  missing:
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round"><path d="M7 12h10"/></svg>',
};

const STATE_LABELS = {
  running: "运行中",
  done: "完成",
  error: "失败",
  missing: "已中断",
};

/* 后端在中断时补写的占位结果（core/agent.py 的 INTERRUPTED_TOOL_RESULT）。 */
const INTERRUPTED_RESULT = "工具调用被中断，未产生结果。";

/* 正在运行的卡片各自有一个计时器，结束后清除。 */
const runningTimers = new WeakMap();

/* ``live`` 为 true 时显示耗时，并在运行期间实时刷新。 */
export function createToolCard(call, { live = false } = {}) {
  const card = document.createElement("details");
  card.className = "tool-call is-running";
  card.open = true;
  card.dataset.toolId = call.id || "";
  if (live) {
    card.dataset.started = String(performance.now());
  }
  card.innerHTML = `
    <summary class="tool-head">
      <span class="tool-node" aria-hidden="true"></span>
      <span class="tool-name"></span>
      <span class="tool-arg"></span>
      <span class="tool-note"></span>
      <span class="tool-elapsed"></span>
      <span class="tool-state visually-hidden"></span>
      <svg class="tool-chevron" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6" /></svg>
    </summary>
    <div class="tool-body">
      <dl class="tool-params"></dl>
      <div class="tool-result" hidden>
        <div class="tool-label-row">
          <span class="tool-output-meta"></span>
          <button class="copy-button" type="button" data-copy>复制</button>
        </div>
        <pre class="tool-output"></pre>
      </div>
    </div>`;

  const name = call.tool_name || "unknown";
  const params =
    call.params && typeof call.params === "object" ? call.params : {};
  card.querySelector(".tool-name").textContent = name;
  card.querySelector(".tool-arg").textContent = summarizeCall(name, params);
  renderParams(card.querySelector(".tool-params"), params);
  setToolState(card, "running");

  if (live) {
    const elapsed = card.querySelector(".tool-elapsed");
    const started = Number(card.dataset.started);
    const tick = () => {
      elapsed.textContent = formatDuration(performance.now() - started);
    };
    tick();
    runningTimers.set(card, window.setInterval(tick, 100));
  }
  return card;
}

export function updateToolCard(card, content) {
  stopTimer(card);

  const raw = typeof content === "string" ? content : formatJson(content);
  const text = formatToolOutput(raw);
  const interrupted = raw.trim() === INTERRUPTED_RESULT;
  const failure = interrupted ? "" : describeFailure(raw);

  if (interrupted) {
    setToolState(card, "missing");
  } else {
    setToolState(card, failure ? "error" : "done");
  }
  card.querySelector(".tool-note").textContent = failure;
  showElapsed(card);

  const resultEl = card.querySelector(".tool-result");
  resultEl.hidden = false;
  resultEl.querySelector(".tool-output").textContent = text || "（无输出）";

  const lines = text ? text.split("\n").length : 0;
  const bytes = new Blob([text || ""]).size;
  resultEl.querySelector(".tool-output-meta").textContent = lines
    ? `${lines} 行 · ${formatBytes(bytes)}`
    : "无输出";

  // 输出较长时默认折叠，摘要行已经说明了做了什么。
  if (text.length > 600 || lines > 12) {
    card.open = false;
  }
}

/* 没有结果的卡片：流被中断，或历史里找不到对应输出。 */
export function settleToolCard(card, label = STATE_LABELS.missing) {
  stopTimer(card);
  setToolState(card, "missing", label);
  showElapsed(card);
}

function setToolState(card, kind, label = STATE_LABELS[kind]) {
  card.classList.remove("is-running", "is-done", "is-error", "is-missing");
  card.classList.add(`is-${kind}`);
  card.querySelector(".tool-node").innerHTML = NODE_ICONS[kind];
  card.querySelector(".tool-state").textContent = label;
}

function stopTimer(card) {
  const timer = runningTimers.get(card);
  if (timer) {
    window.clearInterval(timer);
    runningTimers.delete(card);
  }
}

function showElapsed(card) {
  const elapsed = card.querySelector(".tool-elapsed");
  const started = Number(card.dataset.started);
  elapsed.textContent =
    card.dataset.started && Number.isFinite(started)
      ? formatDuration(performance.now() - started)
      : "";
}

function renderParams(list, params) {
  const entries = Object.entries(params);
  if (entries.length === 0) {
    const row = document.createElement("div");
    row.className = "tool-param";
    const detail = document.createElement("dd");
    detail.textContent = "（无参数）";
    row.append(detail);
    list.append(row);
    return;
  }

  for (const [key, value] of entries) {
    const row = document.createElement("div");
    row.className = "tool-param";
    const term = document.createElement("dt");
    term.textContent = key;
    const detail = document.createElement("dd");
    detail.textContent =
      typeof value === "string" ? value : formatJson(value);
    row.append(term, detail);
    list.append(row);
  }
}

/* 折叠状态下也能看懂这次调用做了什么：一行关键参数。 */
export function summarizeCall(name, params) {
  const text = (key) =>
    typeof params[key] === "string" ? params[key].trim() : "";
  const path = text("path");

  switch (name) {
    case "bash":
      return text("command") ? oneLine(text("command"), "$ ") : "";

    case "read_file": {
      if (!path) {
        return "";
      }
      const start = Number(params.offset);
      const limit = Number(params.limit);
      if (!Number.isInteger(start) || start < 1) {
        return oneLine(path);
      }
      const end = Number.isInteger(limit) && limit > 0 ? start + limit - 1 : null;
      return oneLine(`${path}:${start}${end ? `-${end}` : ""}`);
    }

    case "glob":
    case "grep": {
      const scope = path && path !== "." ? path : "";
      return oneLine([text("pattern"), scope].filter(Boolean).join(" · "));
    }

    case "write_file":
    case "edit_file":
    case "list_dir":
      return oneLine(path || ".");

    default: {
      const first = Object.values(params).find(
        (value) => typeof value === "string" && value.trim(),
      );
      return first ? oneLine(first.trim()) : "";
    }
  }
}

/* 多行内容只取第一行，并提示后面还有内容。 */
function oneLine(value, prefix = "") {
  const [first, ...rest] = value.split("\n");
  return rest.length > 0 ? `${prefix}${first} …` : `${prefix}${first}`;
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

/* 失败时返回一句原因（直接显示在摘要行），成功返回空串。 */
function describeFailure(text) {
  const toolError = text.match(/^Tool '.*' failed:\s*(.*)$/s);
  if (toolError) {
    return firstLine(toolError[1]);
  }
  if (/^Unknown tool:/.test(text) || /^invalid JSON arguments:/.test(text)) {
    return firstLine(text);
  }
  const exit = text.match(/\[exit code: (-?\d+)\]/);
  if (exit && Number(exit[1]) !== 0) {
    return `退出码 ${exit[1]}`;
  }
  return "";
}

function firstLine(text) {
  return String(text).split("\n")[0].trim();
}
