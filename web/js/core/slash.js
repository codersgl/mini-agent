/* 斜杠命令定义与纯解析函数（不依赖 DOM，便于单元测试）。 */

export const SLASH_COMMANDS = [
  {
    name: "compact",
    usage: "/compact",
    description: "把较早的对话压缩成摘要，保留最近几轮",
  },
  {
    name: "context",
    usage: "/context",
    description: "查看当前上下文用量",
  },
  {
    name: "reset",
    usage: "/reset",
    description: "清空当前上下文",
  },
  {
    name: "help",
    usage: "/help",
    description: "查看可用命令",
  },
];

/* 解析 `/name args`；不是命令时返回 null。 */
export function parseSlashCommand(text) {
  const trimmed = String(text ?? "").trim();
  if (!trimmed.startsWith("/")) {
    return null;
  }
  const [head, ...rest] = trimmed.slice(1).split(/\s+/);
  if (!head) {
    return null;
  }
  return { name: head.toLowerCase(), args: rest.join(" ").trim() };
}

export function matchSlashCommands(query) {
  const needle = String(query ?? "").toLowerCase();
  return SLASH_COMMANDS.filter((command) => command.name.startsWith(needle));
}
