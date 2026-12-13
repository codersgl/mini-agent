"""本地 Web 入口：默认只监听回环地址。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import uvicorn
from dotenv import load_dotenv

from ...core.config import load_settings
from ...core.errors import MiniAgentError
from ...storage import SqliteHistoryStore
from .app import create_app
from .sessions import SessionManager


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="mini-agent-web",
        description="mini-agent 的本地 Web 接口（默认仅监听 127.0.0.1）",
    )
    parser.add_argument("--host", default="127.0.0.1", help="监听地址")
    parser.add_argument("--port", type=int, default=8000, help="监听端口")
    parser.add_argument(
        "--db",
        type=Path,
        default=Path("sessions.db"),
        help="会话持久化文件",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="配置文件路径（默认依次读取 ./config.toml 和 ./config.local.toml）",
    )
    parser.add_argument(
        "--static-dir",
        type=Path,
        default=None,
        help="前端静态目录；默认自动使用内置前端（打包在包内）",
    )
    args = parser.parse_args(argv)

    load_dotenv()
    try:
        manager = SessionManager(
            store=SqliteHistoryStore(args.db),
            settings=load_settings(args.config),
        )
    except MiniAgentError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    app = (
        create_app(manager, static_dir=args.static_dir)
        if args.static_dir is not None
        else create_app(manager)
    )
    uvicorn.run(app, host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
