import test from "node:test";
import assert from "node:assert/strict";
import { renderMarkdown } from "../js/chat/markdown.js";

// 在给定全局 polyfill 的情况下运行 fn，结束后恢复原值，避免测试间相互污染。
function withGlobals(globals, fn) {
  const saved = new Map();
  for (const key of Object.keys(globals)) {
    saved.set(key, globalThis[key]);
    globalThis[key] = globals[key];
  }
  try {
    return fn();
  } finally {
    for (const [key, value] of saved) {
      if (value === undefined) {
        delete globalThis[key];
      } else {
        globalThis[key] = value;
      }
    }
  }
}

test("headings", () => {
  assert.equal(renderMarkdown("# Title"), "<h1>Title</h1>");
  assert.equal(renderMarkdown("### Deep"), "<h3>Deep</h3>");
});

test("paragraphs and line breaks", () => {
  assert.equal(renderMarkdown("hello"), "<p>hello</p>");
  assert.equal(renderMarkdown("a\nb"), "<p>a<br>b</p>");
  assert.equal(renderMarkdown("a\n\nb"), "<p>a</p><p>b</p>");
});

test("inline emphasis and code", () => {
  assert.equal(renderMarkdown("**bold**"), "<p><strong>bold</strong></p>");
  assert.equal(renderMarkdown("*em*"), "<p><em>em</em></p>");
  assert.equal(renderMarkdown("~~gone~~"), "<p><del>gone</del></p>");
  assert.equal(
    renderMarkdown("`a < b`"),
    '<p><code class="inline-code">a &lt; b</code></p>',
  );
});

test("links keep query strings intact", () => {
  assert.equal(
    renderMarkdown("[q](https://x.test/?a=1&b=2)"),
    '<p><a href="https://x.test/?a=1&amp;b=2" target="_blank" rel="noreferrer noopener">q</a></p>',
  );
  assert.equal(
    renderMarkdown("see https://x.test/a"),
    '<p>see <a href="https://x.test/a" target="_blank" rel="noreferrer noopener">https://x.test/a</a></p>',
  );
});

test("html is escaped", () => {
  assert.equal(
    renderMarkdown('<img src=x onerror="alert(1)">'),
    "<p>&lt;img src=x onerror=&quot;alert(1)&quot;&gt;</p>",
  );
});

test("fenced code blocks", () => {
  const html = renderMarkdown("```js\nconst a = 1 < 2;\n```");
  assert.match(html, /<span>js<\/span>/);
  assert.match(
    html,
    /<pre><code class="hljs language-js">const a = 1 &lt; 2;<\/code><\/pre>/,
  );
  assert.match(html, /data-copy/);
});

test("tables with alignment", () => {
  const html = renderMarkdown("| A | B |\n| --- | ---: |\n| 1 | 2 |");
  assert.match(html, /<table>/);
  assert.match(html, /<th>A<\/th>/);
  assert.match(html, /<th style="text-align:right">B<\/th>/);
  assert.match(html, /<td>1<\/td>/);
  assert.match(html, /<td style="text-align:right">2<\/td>/);
});

test("nested and task lists", () => {
  assert.equal(
    renderMarkdown("- a\n  - b\n- c"),
    "<ul><li>a<ul><li>b</li></ul></li><li>c</li></ul>",
  );
  assert.equal(
    renderMarkdown("- [x] done\n- [ ] todo"),
    '<ul><li class="task-item"><input class="task-box" type="checkbox" disabled checked>done</li><li class="task-item"><input class="task-box" type="checkbox" disabled>todo</li></ul>',
  );
});

test("blockquote and horizontal rule", () => {
  assert.equal(renderMarkdown("> hi"), "<blockquote><p>hi</p></blockquote>");
  assert.equal(renderMarkdown("---"), "<hr>");
});

// ---- 数学公式（KaTeX） ----

const fakeKatex = {
  renderToString(tex, options) {
    const mode = options && options.displayMode ? "block" : "inline";
    return `<span class="katex-stub katex-${mode}">${tex}</span>`;
  },
};

test("inline math is rendered by katex and survives emphasis syntax", () => {
  withGlobals({ katex: fakeKatex }, () => {
    // $a * b * c$ 里的星号不应被当成斜体
    assert.equal(
      renderMarkdown("计算 $a * b * c$ 的值"),
      '<p>计算 <span class="katex-stub katex-inline">a * b * c</span> 的值</p>',
    );
    // \( ... \) 形式
    assert.equal(
      renderMarkdown("公式 \\(x_i\\) 结束"),
      '<p>公式 <span class="katex-stub katex-inline">x_i</span> 结束</p>',
    );
  });
});

test("block math ($$ ... $$ and \\[ ... \\]) renders as its own block", () => {
  withGlobals({ katex: fakeKatex }, () => {
    assert.equal(
      renderMarkdown("$$\nE = mc^2\n$$"),
      '<div class="math-block"><span class="katex-stub katex-block">E = mc^2</span></div>',
    );
    assert.equal(
      renderMarkdown("\\[ a^2 + b^2 = c^2 \\]"),
      '<div class="math-block"><span class="katex-stub katex-block">a^2 + b^2 = c^2</span></div>',
    );
  });
});

test("unclosed block math is left as plain text", () => {
  withGlobals({ katex: fakeKatex }, () => {
    const html = renderMarkdown("$$\nnot closed");
    assert.match(html, /\$\$/);
    assert.doesNotMatch(html, /katex-stub/);
  });
});

test("currency like $5 to $10 is not treated as math", () => {
  withGlobals({ katex: fakeKatex }, () => {
    const html = renderMarkdown("价格 $5 到 $10 之间");
    assert.doesNotMatch(html, /katex-stub/);
    assert.match(html, /\$5 到 \$10/);
  });
});

test("math falls back to escaped source when katex is unavailable", () => {
  withGlobals({ katex: undefined }, () => {
    assert.equal(
      renderMarkdown("能量 $E=mc^2$"),
      '<p>能量 <span class="math-fallback">$E=mc^2$</span></p>',
    );
  });
});

// ---- 代码高亮（highlight.js） ----

test("code blocks use highlight.js spans when available", () => {
  const fakeHljs = {
    getLanguage: (name) => (name === "js" ? {} : undefined),
    highlight: (code, options) =>
      // 简化模拟：把整个源码包进 keyword span
      ({ value: `<span class="hljs-keyword">${options.language}</span>` }),
  };
  withGlobals({ hljs: fakeHljs }, () => {
    const html = renderMarkdown("```js\nlet x = 1;\n```");
    assert.match(html, /class="hljs language-js"/);
    assert.match(html, /<span class="hljs-keyword">js<\/span>/);
  });
});

test("code blocks fall back to escaped text without highlight.js", () => {
  withGlobals({ hljs: undefined }, () => {
    const html = renderMarkdown("```unknownlang\n<a> & </a>\n```");
    assert.match(html, /&lt;a&gt; &amp; &lt;\/a&gt;/);
    assert.doesNotMatch(html, /hljs-keyword/);
  });
});

// ---- 流式渲染模式：跳过高亮 / 公式排版，只保留结构 ----

test("streaming mode skips highlight.js and KaTeX but keeps structure", () => {
  const fakeHljs = {
    getLanguage: (name) => (name === "js" ? {} : undefined),
    highlight: () => ({ value: '<span class="hljs-keyword">SHOULD_NOT_APPEAR</span>' }),
  };
  withGlobals({ hljs: fakeHljs, katex: fakeKatex }, () => {
    // 代码块：结构（head / pre / code / 复制按钮）保留，但不做高亮。
    const code = renderMarkdown("```js\nlet x = 1;\n```", { streaming: true });
    assert.match(code, /class="hljs language-js"/);
    assert.match(code, /let x = 1;/);
    assert.match(code, /data-copy/);
    assert.doesNotMatch(code, /hljs-keyword/);

    // 行内公式：保留原文，不交给 KaTeX。
    const math = renderMarkdown("能量 $E=mc^2$", { streaming: true });
    assert.doesNotMatch(math, /katex-stub/);
    assert.match(math, /\$E=mc\^2\$/);

    // 默认（最终）渲染仍然做高亮与公式排版。
    assert.match(renderMarkdown("```js\nlet x = 1;\n```"), /hljs-keyword/);
    assert.match(renderMarkdown("能量 $E=mc^2$"), /katex-stub/);
  });
});
