/* 集中查询页面节点，避免各模块重复写选择器。 */

export const els = {
  sidebar: document.querySelector("#sidebar"),
  scrim: document.querySelector("#scrim"),
  menuToggle: document.querySelector("#menuToggle"),
  newChat: document.querySelector("#newChat"),
  newChatKey: document.querySelector("#newChatKey"),
  sessionId: document.querySelector("#sessionId"),
  copySession: document.querySelector("#copySession"),
  resetChat: document.querySelector("#resetChat"),
  chatTitle: document.querySelector("#chatTitle"),

  themeToggle: document.querySelector("#themeToggle"),
  metaThemeColor: document.querySelector("#metaThemeColor"),
  statusDot: document.querySelector("#statusDot"),
  statusText: document.querySelector("#statusText"),
  messages: document.querySelector("#messages"),
  jumpBottom: document.querySelector("#jumpBottom"),
  composer: document.querySelector("#composer"),
  input: document.querySelector("#input"),
  send: document.querySelector("#send"),
  stop: document.querySelector("#stop"),
  queue: document.querySelector("#queue"),
  queueText: document.querySelector("#queueText"),
  queueCancel: document.querySelector("#queueCancel"),

  toasts: document.querySelector("#toasts"),
  srStatus: document.querySelector("#srStatus"),
  welcomeTemplate: document.querySelector("#welcomeTemplate"),
};
