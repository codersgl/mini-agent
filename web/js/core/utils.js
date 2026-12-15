/* 与 DOM 无关的小工具。 */

export function formatDuration(ms) {
  if (!Number.isFinite(ms) || ms < 0) {
    return "0s";
  }
  if (ms < 1000) {
    return `${Math.round(ms)}ms`;
  }
  if (ms < 60000) {
    return `${(ms / 1000).toFixed(1)}s`;
  }
  const minutes = Math.floor(ms / 60000);
  const seconds = Math.round((ms % 60000) / 1000);
  return `${minutes}m ${seconds}s`;
}

export function formatBytes(size) {
  if (size < 1024) {
    return `${size} B`;
  }
  if (size < 1024 * 1024) {
    return `${(size / 1024).toFixed(1)} KB`;
  }
  return `${(size / 1024 / 1024).toFixed(1)} MB`;
}

/* tokens 用量：小数值保留一位小数，达到千/百万后缩写。 */
export function formatTokens(value) {
  const tokens = Number(value);
  if (!Number.isFinite(tokens) || tokens <= 0) {
    return "0";
  }
  if (tokens < 1000) {
    return String(Math.round(tokens));
  }
  if (tokens < 10000) {
    return `${(tokens / 1000).toFixed(1)}k`;
  }
  if (tokens < 1000000) {
    return `${Math.round(tokens / 1000)}k`;
  }
  return `${(tokens / 1000000).toFixed(1)}m`;
}

export function formatJson(value) {
  try {
    return JSON.stringify(value, null, 2);
  } catch (_) {
    return String(value);
  }
}

export function escapeHtml(value) {
  return String(value).replace(
    /[&<>"']/g,
    (character) =>
      ({
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#39;",
      })[character],
  );
}

/* 过长路径只留末尾两段（项目名那一端信息量最大），前面用 … 代替。 */
export function shortenPath(path, maxLength = 44) {
  const flat = String(path ?? "");
  if (flat.length <= maxLength) {
    return flat;
  }
  const separator = flat.includes("\\") ? "\\" : "/";
  const parts = flat.split(/[\\/]+/).filter(Boolean);
  if (parts.length <= 2) {
    return flat;
  }
  const tail = parts.slice(-2).join(separator);
  const drive = /^[A-Za-z]:$/.test(parts[0]) ? `${parts[0]}${separator}` : "";
  const root = !drive && flat.startsWith(separator) ? separator : "";
  return `${drive || root}…${separator}${tail}`;
}

/* 折叠空白并按字符数截断（按码点计数，避免切碎 emoji）。 */
export function clipText(text, limit) {
  const flat = String(text ?? "").replace(/\s+/g, " ").trim();
  const chars = Array.from(flat);
  return chars.length > limit ? `${chars.slice(0, limit - 1).join("")}…` : flat;
}
