/* 应用入口：初始化主题、会话与事件绑定。 */

import { bindEvents } from "./ui/events.js";
import { setSessionLabel, bootstrapSession } from "./chat/session.js";
import { autoResize } from "./ui/composer.js";
import { initReasoning } from "./ui/reasoning.js";
import { setStatus } from "./ui/status.js";
import { applyTheme } from "./ui/theme.js";

async function init() {
  initReasoning();
  bindEvents();
  applyTheme(document.documentElement.dataset.theme || "light", false);
  setSessionLabel(null);
  setStatus("connecting", "正在连接");
  autoResize();
  // 欢迎页由会话引导决定：没有历史时才出现，避免恢复历史前闪现。
  await bootstrapSession();
}

init();
