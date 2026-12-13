/* 侧栏快捷提示由共享配置生成，避免与欢迎页文案重复维护。 */

import { QUICK_PROMPTS } from "../core/config.js";
import { els } from "../core/dom.js";

export function renderSidebarPrompts() {
  if (!els.quickPrompts) {
    return;
  }

  els.quickPrompts.replaceChildren(
    ...QUICK_PROMPTS.map((prompt) => {
      const button = document.createElement("button");
      button.className = "quick-prompt";
      button.type = "button";
      button.dataset.prompt = prompt.prompt;

      const label = document.createElement("span");
      label.textContent = prompt.sidebarLabel;

      const arrow = document.createElement("span");
      arrow.setAttribute("aria-hidden", "true");
      arrow.textContent = "↗";

      button.append(label, arrow);
      return button;
    }),
  );
}
