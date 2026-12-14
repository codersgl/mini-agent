"""本地 Web 入口：默认只监听回环地址。"""

from __future__ import annotations

import argparse
import contextlib
import os
import sys
from pathlib import Path

import uvicorn
from dotenv import load_dotenv

from ...core.config import home_dir, load_settings
from ...core.errors import MiniAgentError
from ...core.trust import get_trust, set_trust
from ...storage import SqliteHistoryStore
from .app import create_app
from .security import SecurityConfig
from .sessions import SessionManager
from .tasks import start_continuation_loop


def _chmod(path: Path, mode: int) -> None:
    """尽力收紧权限（Windows 等无此语义时忽略）。"""
    with contextlib.suppress(OSError):
        os.chmod(path, mode)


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
        default=None,
        help="会话持久化文件（默认 ~/.mini-agent/sessions.db，目录与文件会收紧权限）",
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
    parser.add_argument(
        "--trust-here",
        action="store_true",
        help="信任当前目录，允许把其 AGENTS.md 作为项目指令加载",
    )
    parser.add_argument(
        "--trust-workspace",
        action="append",
        type=Path,
        default=None,
        metavar="DIR",
        help="信任指定工作区目录（可重复），允许加载其 AGENTS.md；"
        "用于按工作区分别加载项目指令",
    )
    args = parser.parse_args(argv)

    load_dotenv()

    # 目录信任：web 为非交互入口，未信任目录默认不加载 AGENTS.md（防注入）。
    agents_trust: bool | None = None
    if args.trust_here:
        set_trust(Path.cwd(), True)
        agents_trust = True
        print(f"已信任当前目录：{Path.cwd()}")
    elif (Path.cwd() / "AGENTS.md").is_file() and get_trust(Path.cwd()) is None:
        print(
            "warning: 当前目录未受信任，AGENTS.md 不会被加载。"
            "如需加载，加 `--trust-here`。",
            file=sys.stderr,
        )

    # 逐个信任工作区目录：这些目录里的 AGENTS.md 会被对应工作区的会话加载。
    for workspace_dir in args.trust_workspace or []:
        target = workspace_dir.expanduser().resolve()
        set_trust(target, True)
        print(f"已信任工作区目录：{target}")

    # 会话库默认放在用户私有目录（~/.mini-agent），并收紧权限：
    # 目录 0700、文件 0600，避免同机其他用户读到明文会话历史（可能含密钥）。
    db_path = args.db
    if db_path is None:
        home = home_dir()
        home.mkdir(parents=True, exist_ok=True)
        _chmod(home, 0o700)
        db_path = home / "sessions.db"

    try:
        store = SqliteHistoryStore(db_path)
        _chmod(db_path, 0o600)
        settings = load_settings(args.config, agents_trust=agents_trust)
        manager = SessionManager(
            store=store,
            settings=settings,
            default_workspace_root=Path.cwd(),
            allowed_workspace_roots=settings.workspace_allowed_roots,
        )
    except MiniAgentError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    # 生成一次性 token，并对回环 Host/Origin 做校验（挡 DNS rebinding / CSRF）。
    # 绑定到 0.0.0.0/:: 时无法预知真实主机名，退化为仅靠 token（仍禁止公网裸奔）。
    security = SecurityConfig()
    if args.host in ("0.0.0.0", "::"):
        security.allowed_hosts = None
        security.allowed_origins = None
        print(
            "warning: 正在监听所有网卡，工具（含 bash）可被远程驱动；"
            "请先加访问控制或用容器隔离。",
            file=sys.stderr,
        )
    else:
        hosts = {
            f"{args.host}:{args.port}",
            f"127.0.0.1:{args.port}",
            f"localhost:{args.port}",
        }
        security.allowed_hosts = tuple(hosts)
        security.allowed_origins = tuple(f"http://{host}" for host in hosts)

    create_kwargs: dict[str, object] = {"security": security}
    if args.static_dir is not None:
        create_kwargs["static_dir"] = args.static_dir
    app = create_app(manager, **create_kwargs)

    # 在 web 进程里轮询「任务完成 → 自动续跑」（续跑要拿进程内的会话锁）。
    start_continuation_loop(manager)

    display_host = "127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host
    print(
        f"mini-agent web: http://{display_host}:{args.port}/?token={security.token}",
        file=sys.stderr,
    )
    uvicorn.run(app, host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
