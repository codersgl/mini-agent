/* 集中查询页面节点，避免各模块重复写选择器。 */

export const els = {
  sidebar: document.querySelector("#sidebar"),
  scrim: document.querySelector("#scrim"),
  menuToggle: document.querySelector("#menuToggle"),
  newChat: document.querySelector("#newChat"),
  sessionId: document.querySelector("#sessionId"),
  copySession: document.querySelector("#copySession"),
  resetChat: document.querySelector("#resetChat"),
  quickPrompts: document.querySelector("#quickPrompts"),
  themeToggle: document.querySelector("#themeToggle"),
  statusDot: document.querySelector("#statusDot"),
  statusText: document.querySelector("#statusText"),
  messages: document.querySelector("#messages"),
  composer: document.querySelector("#composer"),
  input: document.querySelector("#input"),
  send: document.querySelector("#send"),
  stop: document.querySelector("#stop"),
  composerHint: document.querySelector("#composerHint"),
  toasts: document.querySelector("#toasts"),
  srStatus: document.querySelector("#srStatus"),
  welcomeTemplate: document.querySelector("#welcomeTemplate"),
};
