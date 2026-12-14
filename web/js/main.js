/* 应用入口：初始化主题、会话与事件绑定。 */

import { captureTokenFromUrl, getToken } from "./core/auth.js";
import { bindEvents } from "./ui/events.js";
import { setSessionLabel, bootstrapSession } from "./chat/session.js";
import { autoResize } from "./ui/composer.js";
import { initReasoning } from "./ui/reasoning.js";
import { initSettings } from "./ui/settings.js";
import { setStatus } from "./ui/status.js";
import { initTheme } from "./ui/theme.js";

async function init() {
  // 先从启动地址的 ?token= 里取出访问令牌（并从地址栏抹掉）。
  captureTokenFromUrl();
  initTheme();
  initReasoning();
  initSettings();
  bindEvents();
  setSessionLabel(null);
  autoResize();

  if (!getToken()) {
    // 没有令牌：接口会一律 401，直接给出明确指引，避免反复报错。
    setStatus("offline", "缺少访问令牌");
    document.getElementById("messages")?.setAttribute(
      "data-token-missing",
      "true",
    );
    return;
  }

  setStatus("connecting", "正在连接");
  // 欢迎页由会话引导决定：没有历史时才出现，避免恢复历史前闪现。
  await bootstrapSession();
}

init();
