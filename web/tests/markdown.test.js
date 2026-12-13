import test from "node:test";
import assert from "node:assert/strict";
import { renderMarkdown } from "../js/chat/markdown.js";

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
  assert.match(html, /<pre><code>const a = 1 &lt; 2;<\/code><\/pre>/);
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
