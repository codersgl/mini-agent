"""命令行入口：仅负责 I/O，不含 Agent 逻辑。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from dotenv import load_dotenv

from ..bootstrap import build_agent
from ..core.agent import Agent
from ..core.config import (
    REASONING_EFFORTS,
    load_settings,
    normalize_reasoning_effort,
)
from ..core.errors import ConfigError, MiniAgentError

EXIT_COMMANDS = {"exit", "quit"}

REPL_HELP = """可用命令：
  /compact              压缩上下文（保留最近几轮原文）
  /context              查看上下文用量
  /thinking <level>     设置思考强度：none|minimal|low|medium|high
  /reset                清空上下文
  /help                 查看本帮助"""


def _usage_text(agent: Agent) -> str:
    usage = agent.context_usage()
    return (
        f"{usage.tokens:,} / {usage.limit:,} tokens"
        f"（约 {usage.percent:.1f}%，剩余 {usage.remaining:,}）"
    )


def _print_usage(agent: Agent) -> None:
    print(f"[context] {_usage_text(agent)}", file=sys.stderr)


def _handle_command(agent: Agent, line: str) -> bool:
    """处理以 ``/`` 开头的命令；返回 True 表示已消费该行。"""
    command, _, argument = line.partition(" ")
    command = command.lower()
    argument = argument.strip()

    if command == "/reset":
        agent.reset()
        print("上下文已清空")
    elif command == "/compact":
        try:
            result = agent.compact()
        except MiniAgentError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return True
        if not result.compacted:
            print(f"上下文还不需要压缩（共 {result.kept_turns} 轮）")
        else:
            print(
                f"已压缩 {result.summarized_turns} 轮对话："
                f"{result.before.tokens} → {result.after.tokens} tokens"
            )
    elif command == "/context":
        print(_usage_text(agent))
    elif command in {"/thinking", "/effort"}:
        if not argument:
            print(f"当前思考强度：{agent.reasoning_effort or '默认'}")
        else:
            try:
                effort = normalize_reasoning_effort(argument)
            except ConfigError as exc:
                print(f"error: {exc}", file=sys.stderr)
                return True
            agent.set_reasoning_effort(effort)
            print(f"思考强度已设为：{effort or '默认'}")
    elif command == "/help":
        print(REPL_HELP)
    else:
        print(f"未知命令 {command}，输入 /help 查看可用命令")
    return True


def _repl(agent: Agent) -> int:
    print("mini-agent REPL，输入 exit/quit 退出；/help 查看命令")
    while True:
        try:
            line = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0

        if not line:
            continue
        if line.lower() in EXIT_COMMANDS:
            return 0
        if line.startswith("/"):
            _handle_command(agent, line)
            continue

        try:
            print(f"agent> {agent.run(line).content}")
            _print_usage(agent)
        except KeyboardInterrupt:
            print("\n已中断，可以继续输入")
        except MiniAgentError as exc:
            print(f"error: {exc}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="mini-agent",
        description="A minimal tool-using LLM agent",
    )
    parser.add_argument("prompt", nargs="*", help="单轮提问；省略则进入交互模式")
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="配置文件路径（默认依次读取 ./config.toml 和 ./config.local.toml，"
        "可用 MINI_AGENT_CONFIG 覆盖）",
    )
    parser.add_argument(
        "--reasoning-effort",
        choices=REASONING_EFFORTS,
        default=None,
        help="思考强度；覆盖配置文件，默认沿用模型行为",
    )
    args = parser.parse_args(argv)

    load_dotenv()
    try:
        agent = build_agent(load_settings(args.config))
    except MiniAgentError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if args.reasoning_effort:
        agent.set_reasoning_effort(args.reasoning_effort)

    prompt = " ".join(args.prompt).strip()
    if not prompt:
        return _repl(agent)

    try:
        print(agent.run(prompt).content)
        _print_usage(agent)
    except KeyboardInterrupt:
        print("\n已中断", file=sys.stderr)
        return 130
    except MiniAgentError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0
