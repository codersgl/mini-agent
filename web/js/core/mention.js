/* `@` 文件提及的纯解析与回填函数（不依赖 DOM，便于单元测试）。 */

/**
 * 解析光标处的 `@` 文件提及。
 *
 * 返回 `{ start, end, query }`：`start` 是 `@` 的下标，`end` 是光标位置（查询串
 * 的结束处），`query` 是 `@` 与光标之间的查询串（可能为空串）。
 * 光标不在 `@` 提及上下文中时返回 null。
 *
 * 规则：只看光标所在「词」（到上一个空白为止）里最后一个 `@`；`@` 前面紧贴
 * 字母、数字等（例如邮箱 `foo@bar.com`）不算提及；查询串里不能再出现 `@`。
 */
export function extractMentionQuery(text, caret) {
  const source = String(text ?? "");
  const raw = caret === undefined || caret === null ? source.length : Number(caret);
  const end = Number.isFinite(raw)
    ? Math.max(0, Math.min(Math.trunc(raw), source.length))
    : source.length;

  let start = end;
  while (start > 0 && !/\s/.test(source[start - 1])) {
    start -= 1;
  }
  const word = source.slice(start, end);
  const at = word.lastIndexOf("@");
  if (at < 0) {
    return null;
  }
  if (at > 0 && /[A-Za-z0-9._%+-]/.test(word[at - 1])) {
    return null;
  }
  const query = word.slice(at + 1);
  if (query.includes("@")) {
    return null;
  }
  return { start: start + at, end, query };
}

/** 把工作区相对路径格式化为提及文本；含空白的路径用引号包起来。 */
export function formatMention(path) {
  const value = String(path ?? "");
  if (!value) {
    return "@";
  }
  return /\s/.test(value) ? `@"${value}"` : `@${value}`;
}

/**
 * 用选中的文件路径替换 `mention` 覆盖的文本。
 *
 * 返回新的 `{ text, caret }`：末尾自动补一个空格（若原文后面不是空白）方便继续
 * 输入，`caret` 指向插入文本之后。
 */
export function applyMention(text, mention, path) {
  const source = String(text ?? "");
  const start = Math.max(0, Math.min(mention.start, source.length));
  const end = Math.max(start, Math.min(mention.end, source.length));
  const token = formatMention(path);
  const before = source.slice(0, start);
  const after = source.slice(end);
  const spacer = after.startsWith(" ") || after.startsWith("\n") ? "" : " ";
  const inserted = token + spacer;
  return {
    text: before + inserted + after,
    caret: before.length + inserted.length,
  };
}
