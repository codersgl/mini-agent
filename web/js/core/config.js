/* 全局常量：存储键、欢迎页示例与静态图标。 */

export const STORAGE_KEYS = {
  session: "mini-agent:session",
  workspace: "mini-agent:workspace",
  collapsedWorkspaces: "mini-agent:collapsed-workspaces",
  theme: "mini-agent:theme",
  reasoning: "mini-agent:reasoning",
  sendMode: "mini-agent:send-mode",
  model: "mini-agent:model",
};

/* 思考强度选项；value 为空表示交给模型默认行为。 */
export const REASONING_OPTIONS = [
  { value: "", label: "默认" },
  { value: "none", label: "关闭" },
  { value: "low", label: "低" },
  { value: "medium", label: "中" },
  { value: "high", label: "高" },
  { value: "max", label: "最高" },
];

/* 生成过程中的输入框占位文案：提示回车可以排队发送下一条。 */
export const STREAMING_PLACEHOLDER = "继续输入，回车排队发送下一条…";

/* 欢迎页的示例任务，点击后填入输入框。 */
export const QUICK_PROMPTS = [
  {
    prompt: "用 bash 看一下当前目录里有哪些文件，并总结项目结构",
    cardTitle: "看看项目结构",
    cardBody: "列出当前目录并总结这个仓库。",
  },
  {
    prompt: "读取 README.md，用三句话总结这个项目",
    cardTitle: "总结 README",
    cardBody: "让 Agent 阅读文档并提炼重点。",
  },
  {
    prompt: "搜索项目里的 TODO 和 FIXME，并列出文件和行号",
    cardTitle: "搜索 TODO",
    cardBody: "用 grep 找出待办与遗留问题。",
  },
];

export const ASSISTANT_AVATAR = `
  <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
    <path d="M5 6.5 10.5 12 5 17.5" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" />
    <rect class="glyph-block" x="12.5" y="15" width="7.5" height="3.4" rx="0.8" />
  </svg>`;
