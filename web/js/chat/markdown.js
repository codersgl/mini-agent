/* 轻量 Markdown 渲染器：先转义，再生成受控标签，输出可安全插入 innerHTML。 */

import { escapeHtml } from "../core/utils.js";

const LIST_ITEM_RE = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/;

export function renderMarkdown(text) {
  const lines = String(text ?? "").replace(/\r\n?/g, "\n").split("\n");
  let html = "";
  let index = 0;

  while (index < lines.length) {
    const line = lines[index];

    const fence = line.match(/^\s*(```+|~~~+)\s*([^\s`]*)\s*$/);
    if (fence) {
      const marker = fence[1][0];
      const language = fence[2] || "";
      const code = [];
      index += 1;
      while (index < lines.length && !isFenceClose(lines[index], marker)) {
        code.push(lines[index]);
        index += 1;
      }
      if (index < lines.length) {
        index += 1;
      }
      html += renderCodeBlock(code.join("\n"), language);
      continue;
    }

    if (!line.trim()) {
      index += 1;
      continue;
    }

    const heading = line.match(/^(#{1,6})\s+(.*?)(?:\s+#+)?\s*$/);
    if (heading) {
      const level = heading[1].length;
      html += `<h${level}>${renderInlineBlock(heading[2])}</h${level}>`;
      index += 1;
      continue;
    }

    if (/^\s*([-*_])(?:\s*\1){2,}\s*$/.test(line)) {
      html += "<hr>";
      index += 1;
      continue;
    }

    if (/^\s*>/.test(line)) {
      const quote = [];
      while (index < lines.length && /^\s*>/.test(lines[index])) {
        quote.push(lines[index].replace(/^\s*>\s?/, ""));
        index += 1;
      }
      html += `<blockquote>${renderMarkdown(quote.join("\n"))}</blockquote>`;
      continue;
    }

    if (isTableStart(lines, index)) {
      const table = consumeTable(lines, index);
      html += table.html;
      index = table.next;
      continue;
    }

    if (LIST_ITEM_RE.test(line)) {
      const list = consumeList(lines, index);
      html += renderList(list.lines);
      index = list.next;
      continue;
    }

    const paragraph = [];
    while (index < lines.length) {
      if (!lines[index].trim() || isBlockStart(lines, index)) {
        break;
      }
      paragraph.push(lines[index]);
      index += 1;
    }
    html += renderTextBlock(paragraph.join("\n"));
  }

  return html;
}

function isFenceClose(line, marker) {
  return new RegExp(`^\\s*${marker}{3,}\\s*$`).test(line);
}

function isBlockStart(lines, index) {
  const line = lines[index];
  return (
    /^\s*(```+|~~~+)/.test(line) ||
    /^#{1,6}\s+/.test(line) ||
    /^\s*([-*_])(?:\s*\1){2,}\s*$/.test(line) ||
    /^\s*>/.test(line) ||
    LIST_ITEM_RE.test(line) ||
    isTableStart(lines, index)
  );
}

function renderTextBlock(block) {
  return block
    .split(/\n{2,}/)
    .filter((paragraph) => paragraph.trim())
    .map((paragraph) => `<p>${renderInlineBlock(paragraph)}</p>`)
    .join("");
}

function renderInlineBlock(text) {
  const pieces = String(text ?? "").split(/(`[^`\n]+`)/g);
  let html = "";

  for (const piece of pieces) {
    if (!piece) {
      continue;
    }
    if (piece.startsWith("`") && piece.endsWith("`") && piece.length >= 2) {
      html += `<code class="inline-code">${escapeHtml(piece.slice(1, -1))}</code>`;
    } else {
      html += renderInline(piece);
    }
  }

  return html.replace(/\n/g, "<br>");
}

function renderInline(text) {
  let html = escapeHtml(text);

  html = html.replace(/~~([^~\n]+)~~/g, "<del>$1</del>");
  html = html.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
  html = html.replace(/__([^_\n]+)__/g, "<strong>$1</strong>");
  html = html.replace(/(^|[^\w*])\*([^*\n]+)\*/g, "$1<em>$2</em>");
  html = html.replace(/(^|[^\w_])_([^_\n]+)_/g, "$1<em>$2</em>");

  // 先把 Markdown 链接换成占位符，避免自动链接把锚点内部的 URL 二次包裹。
  const links = [];
  html = html.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, (_, label, url) => {
    const token = `\u0000LINK${links.length}\u0000`;
    links.push(
      `<a href="${url}" target="_blank" rel="noreferrer noopener">${label}</a>`,
    );
    return token;
  });
  html = html.replace(
    /(^|[\s(])(https?:\/\/[^\s<)]+)/g,
    '$1<a href="$2" target="_blank" rel="noreferrer noopener">$2</a>',
  );
  html = html.replace(/\u0000LINK(\d+)\u0000/g, (_, index) => links[Number(index)]);

  return html;
}

function isTableStart(lines, index) {
  return (
    index + 1 < lines.length &&
    lines[index].includes("|") &&
    isTableSeparator(lines[index + 1])
  );
}

function isTableSeparator(line) {
  return /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$/.test(line);
}

function splitTableRow(line) {
  let row = line.trim();
  if (row.startsWith("|")) {
    row = row.slice(1);
  }
  if (row.endsWith("|")) {
    row = row.slice(0, -1);
  }
  return row.split("|").map((cell) => cell.trim());
}

function consumeTable(lines, start) {
  const header = splitTableRow(lines[start]);
  const separators = splitTableRow(lines[start + 1]);
  const aligns = separators.map((cell) => {
    const left = cell.startsWith(":");
    const right = cell.endsWith(":");
    if (left && right) {
      return "center";
    }
    if (right) {
      return "right";
    }
    return left ? "left" : "";
  });

  let index = start + 2;
  const rows = [];
  while (index < lines.length && lines[index].includes("|") && lines[index].trim()) {
    rows.push(splitTableRow(lines[index]));
    index += 1;
  }

  const head = header
    .map((cell, column) => {
      const align = aligns[column] ? ` style="text-align:${aligns[column]}"` : "";
      return `<th${align}>${renderInlineBlock(cell)}</th>`;
    })
    .join("");
  const body = rows
    .map((row) => {
      const cells = header.map((_, column) => {
        const align = aligns[column]
          ? ` style="text-align:${aligns[column]}"`
          : "";
        return `<td${align}>${renderInlineBlock(row[column] ?? "")}</td>`;
      });
      return `<tr>${cells.join("")}</tr>`;
    })
    .join("");

  return {
    html: `<div class="table-wrap"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`,
    next: index,
  };
}

function consumeList(lines, start) {
  const block = [];
  let index = start;

  while (index < lines.length) {
    const line = lines[index];
    if (LIST_ITEM_RE.test(line) || /^\s{2,}\S/.test(line)) {
      block.push(line);
      index += 1;
      continue;
    }
    if (!line.trim()) {
      let next = index + 1;
      while (next < lines.length && !lines[next].trim()) {
        next += 1;
      }
      if (
        next < lines.length &&
        (LIST_ITEM_RE.test(lines[next]) || /^\s{2,}\S/.test(lines[next]))
      ) {
        block.push("");
        index += 1;
        continue;
      }
    }
    break;
  }

  return { lines: block, next: index };
}

function renderList(lines) {
  const root = { indent: -1, items: [] };
  const stack = [root];

  for (const line of lines) {
    if (!line.trim()) {
      continue;
    }

    const match = line.match(LIST_ITEM_RE);
    if (match) {
      const indent = match[1].replace(/\t/g, "    ").length;
      const marker = match[2];
      const ordered = /^\d/.test(marker);
      const item = {
        indent,
        ordered,
        number: ordered ? Number.parseInt(marker, 10) : null,
        content: match[3],
        lines: [],
        items: [],
      };

      while (stack.length > 1 && stack[stack.length - 1].indent >= indent) {
        stack.pop();
      }
      stack[stack.length - 1].items.push(item);
      stack.push(item);
      continue;
    }

    const current = stack[stack.length - 1];
    if (current !== root) {
      current.lines.push(line.trim());
    }
  }

  return renderListContainer(root);
}

function renderListContainer(container) {
  let html = "";
  let index = 0;

  while (index < container.items.length) {
    const ordered = container.items[index].ordered;
    let end = index + 1;
    while (end < container.items.length && container.items[end].ordered === ordered) {
      end += 1;
    }

    const tag = ordered ? "ol" : "ul";
    const first = container.items[index];
    const start =
      ordered && first.number && first.number !== 1
        ? ` start="${first.number}"`
        : "";
    html += `<${tag}${start}>`;
    for (const item of container.items.slice(index, end)) {
      html += renderListItem(item);
    }
    html += `</${tag}>`;
    index = end;
  }

  return html;
}

function renderListItem(item) {
  let content = [item.content, ...item.lines].join("\n").trim();
  let task = "";
  const taskMatch = content.match(/^\[([ xX])\]\s+([\s\S]*)$/);
  if (taskMatch) {
    const checked = taskMatch[1].toLowerCase() === "x";
    task = `<input class="task-box" type="checkbox" disabled${
      checked ? " checked" : ""
    }>`;
    content = taskMatch[2];
  }

  return `<li${task ? ' class="task-item"' : ""}>${task}${renderInlineBlock(
    content,
  )}${renderListContainer(item)}</li>`;
}

function renderCodeBlock(code, lang) {
  const language =
    String(lang || "")
      .replace(/[^\w+#.-]/g, "")
      .slice(0, 24) || "text";

  return `
    <div class="code-block">
      <div class="code-head">
        <span>${escapeHtml(language)}</span>
        <button class="copy-button" type="button" data-copy>复制</button>
      </div>
      <pre><code>${escapeHtml(code)}</code></pre>
    </div>`;
}
