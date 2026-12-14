"""Web 层安全中间件：一次性 token 鉴权 + Host/Origin/CSRF 校验。

mini-agent 的 ``bash`` 工具能以进程权限执行任意命令，所以本地 Web 也必须门禁
——**谁能访问，谁就能驱动 Agent**。这里提供：

- 启动时生成一次性 token（``secrets.token_urlsafe``），随访问地址打印；受保护路径
  要求 ``Authorization: Bearer <token>``（``hmac.compare_digest`` 定长比较）；
- 改写类请求校验 ``Origin``（挡跨站调用），并要求 ``Content-Type: application/json``
  （挡跨站表单 CSRF）；
- 校验 ``Host`` 头必须是本服务自身（挡 DNS rebinding，可选）；
- 限制请求体大小；统一附加安全响应头（``nosniff`` / ``referrer-policy`` / CSP）。

中间件为纯 ASGI 实现，且不读取请求体，因此不影响 ``/messages/stream`` 的 SSE 流式输出。
"""

from __future__ import annotations

import hmac
import secrets
import threading
import time
from dataclasses import dataclass, field

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

DEFAULT_MAX_BODY = 20_000_000  # 20 MB：为粘贴的图片（base64）预留空间
_CHANGING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

# 允许内联脚本/样式：index.html 有主题自举的内联 <script>，KaTeX 也会注入内联样式。
# 仍禁止外部脚本/图片/框架，并禁止被其它页面用 <frame> 嵌入。
_CSP = (
    "default-src 'self'; "
    "img-src 'self' data: blob:; "
    "style-src 'self' 'unsafe-inline'; "
    "script-src 'self' 'unsafe-inline'; "
    "font-src 'self' data:; "
    "connect-src 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'"
)


@dataclass
class SecurityConfig:
    """Web 层安全配置。默认即"强制 token + 改写需 JSON + 限制体积"。"""

    token: str = field(default_factory=lambda: secrets.token_urlsafe(24))
    # 受 token 保护的路径前缀；静态资源放行，以便页面先加载、再用 URL 里的 token 自举。
    protected_prefix: str = "/sessions"
    # 额外需要鉴权的路径前缀：工作区目录浏览 ``/fs`` 与后台任务接口 ``/tasks``。
    extra_protected_prefixes: tuple[str, ...] = ("/fs", "/tasks")
    require_token: bool = True
    require_json: bool = True
    max_body: int = DEFAULT_MAX_BODY
    # 允许的 Host（含端口，如 ``"127.0.0.1:8000"``）。``None`` 表示不校验。
    allowed_hosts: tuple[str, ...] | None = None
    # 允许的 Origin（如 ``"http://127.0.0.1:8000"``）。``None`` 表示不校验。
    allowed_origins: tuple[str, ...] | None = None
    # 简单固定窗口限流：每个客户端在 ``rate_window`` 秒内最多 ``rate_limit`` 次。
    # ``0`` 表示不限流。
    rate_limit: int = 600
    rate_window: float = 60.0


def _is_protected(path: str, prefix: str) -> bool:
    return path == prefix or path.startswith(prefix + "/")


class SecurityMiddleware:
    def __init__(self, app: ASGIApp, config: SecurityConfig) -> None:
        self.app = app
        self.config = config
        # 每个客户端的 (窗口起点, 计数)。受保护接口的简单固定窗口限流。
        self._rate: dict[str, tuple[float, int]] = {}
        self._rate_lock = threading.Lock()

    def _rate_ok(self, client: str) -> bool:
        limit = self.config.rate_limit
        if not limit:
            return True
        now = time.monotonic()
        window = max(1.0, self.config.rate_window)
        with self._rate_lock:
            start, count = self._rate.get(client, (now, 0))
            if now - start >= window:
                start, count = now, 0
            count += 1
            self._rate[client] = (start, count)
            return count <= limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope)
        rejection = self._check_request(
            request,
            scope,
            request.method.upper(),
            scope.get("path", ""),
        )
        if rejection is not None:
            status, detail = rejection
            await self._reject(scope, receive, send, status, detail)
            return

        await self.app(scope, receive, self._with_headers(send))

    def _check_request(
        self, request: Request, scope: Scope, method: str, path: str
    ) -> tuple[int, str] | None:
        """依次执行各项检查，返回第一处拒绝的 ``(状态码, 说明)``；全部通过返回 None。"""
        # Host 头必须始终是本服务自身（挡 DNS rebinding），对静态资源也生效。
        rejection = self._check_host(request)
        if rejection is not None:
            return rejection
        if not self._path_protected(path):
            return None
        rejection = self._check_rate(scope)
        if rejection is not None:
            return rejection
        if method in _CHANGING_METHODS:
            rejection = self._check_csrf(request)
            if rejection is not None:
                return rejection
        rejection = self._check_body_size(request)
        if rejection is not None:
            return rejection
        return self._check_token(request)

    def _path_protected(self, path: str) -> bool:
        prefixes = (self.config.protected_prefix, *self.config.extra_protected_prefixes)
        return any(_is_protected(path, prefix) for prefix in prefixes)

    def _check_host(self, request: Request) -> tuple[int, str] | None:
        allowed = self.config.allowed_hosts
        if allowed is None:
            return None
        if request.headers.get("host", "") in allowed:
            return None
        return 403, "Not this server's host."

    def _check_rate(self, scope: Scope) -> tuple[int, str] | None:
        if not self.config.rate_limit:
            return None
        client = scope.get("client")
        key = client[0] if client else "unknown"
        if self._rate_ok(key):
            return None
        return 429, "Too many requests; please slow down."

    def _check_csrf(self, request: Request) -> tuple[int, str] | None:
        """改写类请求的同源 Origin 校验 + JSON Content-Type 校验（挡 CSRF）。"""
        cfg = self.config
        origin = request.headers.get("origin")
        # 无 Origin 的同源请求（fetch 同源通常不带）放行；带了就必须同源。
        if (
            cfg.allowed_origins is not None
            and origin is not None
            and origin not in cfg.allowed_origins
        ):
            return 403, "Cross-origin request refused."
        if cfg.require_json:
            ctype = (
                (request.headers.get("content-type") or "")
                .split(";")[0]
                .strip()
                .lower()
            )
            # 只有"带 body 或声明了 content-type"时才强制 JSON：挡掉跨站表单，
            # 又不误伤无 body 的 POST /sessions、/reset、DELETE 等。
            if (ctype or self._has_body(request)) and ctype != "application/json":
                return 415, "Content-Type must be application/json."
        return None

    def _check_body_size(self, request: Request) -> tuple[int, str] | None:
        cfg = self.config
        if not cfg.max_body:
            return None
        raw_len = request.headers.get("content-length")
        if raw_len is None:
            return None
        try:
            length = int(raw_len)
        except ValueError:
            return 400, "Invalid Content-Length header."
        if length > cfg.max_body:
            return 413, "Request body too large."
        return None

    def _check_token(self, request: Request) -> tuple[int, str] | None:
        cfg = self.config
        if not cfg.require_token:
            return None
        given = ""
        auth = request.headers.get("authorization", "")
        if auth.startswith("Bearer "):
            given = auth[7:]
        if not given or not hmac.compare_digest(given.encode(), cfg.token.encode()):
            return 401, (
                "Missing or invalid token. Open the address printed by "
                "mini-agent-web (it carries ?token=...)."
            )
        return None

    @staticmethod
    def _has_body(request: Request) -> bool:
        raw_len = request.headers.get("content-length")
        if raw_len is None:
            return False
        try:
            return int(raw_len) > 0
        except ValueError:
            return False

    @staticmethod
    def _with_headers(send: Send):
        async def wrapped(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = message.setdefault("headers", [])
                existing = {name.lower() for name, _ in headers}
                extra = [
                    (b"x-content-type-options", b"nosniff"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"content-security-policy", _CSP.encode()),
                ]
                for name, value in extra:
                    if name not in existing:
                        headers.append((name, value))
            await send(message)

        return wrapped

    @staticmethod
    async def _reject(
        scope: Scope, receive: Receive, send: Send, status: int, detail: str
    ) -> None:
        response = JSONResponse({"detail": detail}, status_code=status)
        await response(scope, receive, send)
