"""命令行入口：仅负责 I/O，不含 Agent 逻辑。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from dotenv import load_dotenv

from ..bootstrap import build_agent
from ..core.agent import Agent
from ..core.config import load_settings
from ..core.errors import MiniAgentError

EXIT_COMMANDS = {"exit", "quit"}


def _repl(agent: Agent) -> int:
    print("mini-agent REPL，输入 exit/quit 退出，/reset 清空上下文")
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
        if line == "/reset":
            agent.reset()
            print("上下文已清空")
            continue

        try:
            print(f"agent> {agent.run(line).content}")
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
    args = parser.parse_args(argv)

    load_dotenv()
    try:
        agent = build_agent(load_settings(args.config))
    except MiniAgentError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    prompt = " ".join(args.prompt).strip()
    if not prompt:
        return _repl(agent)

    try:
        print(agent.run(prompt).content)
    except KeyboardInterrupt:
        print("\n已中断", file=sys.stderr)
        return 130
    except MiniAgentError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0
