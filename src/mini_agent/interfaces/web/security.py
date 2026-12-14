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

DEFAULT_MAX_BODY = 1_000_000  # 1 MB，足够容纳一条用户消息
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

        cfg = self.config
        request = Request(scope)
        path = scope.get("path", "")
        method = request.method.upper()

        # Host 头必须是本服务自身（挡 DNS rebinding）。
        if cfg.allowed_hosts is not None:
            host = request.headers.get("host", "")
            if host not in cfg.allowed_hosts:
                await self._reject(scope, receive, send, 403, "Not this server's host.")
                return

        protected = _is_protected(path, cfg.protected_prefix)
        if protected and cfg.rate_limit:
            client = scope.get("client")
            key = client[0] if client else "unknown"
            if not self._rate_ok(key):
                await self._reject(
                    scope, receive, send, 429, "Too many requests; please slow down."
                )
                return

        if protected:
            if method in _CHANGING_METHODS and cfg.allowed_origins is not None:
                origin = request.headers.get("origin")
                # 无 Origin 的同源请求（fetch 同源通常不带）放行；带了就必须同源。
                if origin is not None and origin not in cfg.allowed_origins:
                    await self._reject(
                        scope, receive, send, 403, "Cross-origin request refused."
                    )
                    return

            if method in _CHANGING_METHODS and cfg.require_json:
                ctype = (
                    (request.headers.get("content-type") or "")
                    .split(";")[0]
                    .strip()
                    .lower()
                )
                has_body = self._has_body(request)
                # 只有"带 body 或声明了 content-type"时才强制 JSON：
                # 挡掉跨站表单（application/x-www-form-urlencoded 且有 body），
                # 又不误伤无 body 的 POST /sessions、/reset、DELETE 等。
                if (ctype or has_body) and ctype != "application/json":
                    await self._reject(
                        scope,
                        receive,
                        send,
                        415,
                        "Content-Type must be application/json.",
                    )
                    return

            if cfg.max_body:
                raw_len = request.headers.get("content-length")
                if raw_len is not None:
                    try:
                        length = int(raw_len)
                    except ValueError:
                        await self._reject(
                            scope, receive, send, 400, "Invalid Content-Length header."
                        )
                        return
                    if length > cfg.max_body:
                        await self._reject(
                            scope, receive, send, 413, "Request body too large."
                        )
                        return

            if cfg.require_token:
                given = ""
                auth = request.headers.get("authorization", "")
                if auth.startswith("Bearer "):
                    given = auth[7:]
                if not given or not hmac.compare_digest(
                    given.encode(), cfg.token.encode()
                ):
                    await self._reject(
                        scope,
                        receive,
                        send,
                        401,
                        "Missing or invalid token. Open the address printed by "
                        "mini-agent-web (it carries ?token=...).",
                    )
                    return

        await self.app(scope, receive, self._with_headers(send))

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
