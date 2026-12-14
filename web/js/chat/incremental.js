/* 流式增量渲染：把累积文本按「顶层块」做前缀 diff，稳定块冻结不动，只重建变化的尾部块。
 *
 * 旧做法（renderAnswer）每到节流点都 answer.innerHTML = renderMarkdown(整段文本)，
 * 会把整段答案的 DOM 全部重建 + 重排，成本随长度增长，长回答下每次重渲染就会掉帧。
 * 这里改为：整段解析本身很便宜，但 DOM 只对「变化的块」动手，稳定块一次追加、不再触碰。
 *
 * 最终正确性由 flush 阶段的整段全量渲染兜底（见 messages.js 的 flushAnswerRender），
 * 因此流式期间允许短暂的块边界误差（例如某个列表/代码块尚未闭合）。
 */

import { renderMarkdownBlocks } from "./markdown.js";

export function createIncrementalState() {
  return { htmls: [], nodes: [] };
}

/* 把 text 的增量渲染进 answerEl。
 * state.htmls[i] 记录第 i 个块的 HTML；state.nodes[i] 记录它对应的顶层 DOM 节点组。
 * 只从「第一个发生变化的块」开始重建，之前的块原样保留。 */
export function renderIncrementalStream(answerEl, text, state) {
  const blocks = renderMarkdownBlocks(text, { streaming: true });

  const min = Math.min(blocks.length, state.htmls.length);
  let common = 0;
  while (common < min && blocks[common] === state.htmls[common]) {
    common += 1;
  }

  // 移除从 common 起所有已过时/多余的块节点。
  for (let i = common; i < state.nodes.length; i += 1) {
    for (const node of state.nodes[i]) {
      node.remove();
    }
  }
  state.htmls.length = common;
  state.nodes.length = common;

  if (common >= blocks.length) {
    return;
  }

  const fragment = document.createDocumentFragment();
  for (let i = common; i < blocks.length; i += 1) {
    const template = document.createElement("template");
    template.innerHTML = blocks[i];
    const nodes = Array.from(template.content.childNodes);
    for (const node of nodes) {
      fragment.appendChild(node);
    }
    state.htmls.push(blocks[i]);
    state.nodes.push(nodes);
  }
  answerEl.appendChild(fragment);
}
