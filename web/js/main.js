/* 应用入口：初始化主题、会话与事件绑定。 */

import { bindEvents } from "./ui/events.js";
import { setSessionLabel, bootstrapSession } from "./chat/session.js";
import { showWelcome } from "./chat/messages.js";
import { autoResize } from "./ui/composer.js";
import { renderSidebarPrompts } from "./ui/prompts.js";
import { setStatus } from "./ui/status.js";
import { applyTheme } from "./ui/theme.js";

async function init() {
  bindEvents();
  applyTheme(document.documentElement.dataset.theme || "light", false);
  renderSidebarPrompts();
  setSessionLabel(null);
  setStatus("connecting", "正在连接");
  showWelcome();
  autoResize();
  await bootstrapSession();
}

init();
