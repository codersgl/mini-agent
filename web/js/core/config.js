/* 全局常量：存储键、默认文案与静态图标。 */

export const STORAGE_KEYS = {
  session: "mini-agent:session",
  theme: "mini-agent:theme",
};

export const DEFAULT_HINT = "本地接口 · 工具调用实时可见";

/* 侧栏快捷入口与欢迎页示例卡片共用同一份提示词，避免文案重复维护。 */
export const QUICK_PROMPTS = [
  {
    prompt: "用 bash 看一下当前目录里有哪些文件，并总结项目结构",
    sidebarLabel: "查看当前目录",
    cardIndex: "01",
    cardTitle: "看看项目结构",
    cardBody: "列出当前目录并总结这个仓库。",
  },
  {
    prompt: "读取 README.md，用三句话总结这个项目",
    sidebarLabel: "总结 README.md",
    cardIndex: "02",
    cardTitle: "总结 README",
    cardBody: "让 Agent 阅读文档并提炼重点。",
  },
  {
    prompt: "搜索项目里的 TODO 和 FIXME，并列出文件和行号",
    sidebarLabel: "搜索 TODO",
    cardIndex: "03",
    cardTitle: "搜索 TODO",
    cardBody: "用 grep 找出待办与遗留问题。",
  },
];

export const ASSISTANT_AVATAR = `
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true">
    <path d="M12 3v18M4.2 7.5l15.6 9M19.8 7.5l-15.6 9" />
  </svg>`;
