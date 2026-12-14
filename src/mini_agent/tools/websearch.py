"""DeepSeek 网页搜索与抓取工具。

封装 DeepSeek 的原始 JSON 接口：

- Search: ``POST {base}/v1/tools/search`` —— 按 query 返回结构化网页结果。
- Fetch:  ``POST {base}/v1/tools/fetch``  —— 抓取单个网页并以 Markdown 返回正文。

两者都使用与模型相同的 Bearer 鉴权，按「每 1000 次成功请求 5 元」计费
（``count`` 不影响单次请求价格）。接口为只读；408/429/5xx 建议退避后重试。

工具遵循 :mod:`mini_agent.tools.base` 的契约：``__call__`` 只返回 ``str``，
失败抛带清晰信息的异常，由 ``Agent._execute`` 转交模型。``client`` 可注入，
便于用无网络的假实现做单元测试。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import urlsplit

import httpx

from .base import Tool, ToolRegistry

DEFAULT_TIMEOUT = 20.0
DEFAULT_COUNT = 5
MAX_COUNT = 50
DEFAULT_MAX_CONTENT_CHARS = 20_000
DEFAULT_MAX_FETCH_CHARS = 50_000
MAX_QUERY_CHARS = 128
MAX_URL_CHARS = 8192

# 常见错误码对应的可读提示，便于模型/用户判断是否值得重试。
_STATUS_HINTS: dict[int, str] = {
    400: "请求不合法",
    401: "API Key 缺失或无效",
    402: "账号余额不足，请充值后重试",
    403: "Fetch 请求被安全策略拒绝",
    404: "未能获取可用的网页内容",
    408: "读取请求体超时，可稍后重试",
    413: "请求体超过大小限制",
    429: "超过 QPS 限制，请退避后重试",
    500: "服务器内部错误，可稍后重试",
    504: "下游请求超时，可稍后重试",
}


class WebClient(Protocol):
    """搜索/抓取后端的最小协议，方便注入假实现做测试。"""

    def search(self, payload: dict[str, Any]) -> dict[str, Any]: ...

    def fetch(self, url: str) -> dict[str, Any]: ...


def _api_base(base_url: str) -> str:
    """把 provider 的 base_url 归一化为工具接口根地址。

    兼容 ``https://api.deepseek.com`` 与 ``https://api.deepseek.com/v1`` 两种写法，
    统一产出不带 ``/v1`` 的根，之后拼接 ``/v1/tools/...`` 即可，避免出现
    ``/v1/v1/tools/...``。
    """
    base = (base_url or "https://api.deepseek.com").rstrip("/")
    if base.endswith("/v1"):
        base = base[: -len("/v1")]
    return base


def _error_message(response: httpx.Response) -> str:
    detail = ""
    try:
        error = response.json().get("error") or {}
        detail = str(error.get("message") or "")
    except ValueError:
        detail = response.text[:200]
    hint = _STATUS_HINTS.get(response.status_code, "")
    head = f"DeepSeek 网页接口错误 {response.status_code}"
    if hint:
        head += f": {hint}"
    if detail:
        head += f"（{detail}）"
    return head


class DeepSeekWebClient:
    """最小 HTTP 客户端，封装 DeepSeek Search / Fetch 接口。"""

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.deepseek.com",
        *,
        timeout: float = DEFAULT_TIMEOUT,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not api_key:
            raise ValueError("DeepSeek API key 不能为空")
        self._client = httpx.Client(
            base_url=_api_base(base_url),
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            timeout=timeout,
            transport=transport,
        )

    def search(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._post("/v1/tools/search", payload)

    def fetch(self, url: str) -> dict[str, Any]:
        return self._post("/v1/tools/fetch", {"url": url})

    def close(self) -> None:
        self._client.close()

    def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            response = self._client.post(path, json=payload)
        except httpx.TimeoutException as exc:
            raise TimeoutError(f"DeepSeek 网页接口请求超时: {path}") from exc
        except httpx.HTTPError as exc:
            raise RuntimeError(f"DeepSeek 网页接口网络错误: {exc}") from exc
        if response.status_code != httpx.codes.OK:
            raise RuntimeError(_error_message(response))
        try:
            return response.json()
        except ValueError as exc:
            raise RuntimeError("DeepSeek 网页接口返回了非法 JSON") from exc


@dataclass(kw_only=True)
class WebSearchTool(Tool):
    name: str = "web_search"
    description: str = (
        "Search the live web via DeepSeek and return ranked results with "
        "title/url/date/summary. Use for up-to-date or external information. "
        'The query supports operators such as site:, -site:, "exact phrase", '
        "-word, lang:zh,en, after:YYYY, before:YYYY."
    )
    parameters: dict[str, Any] = field(
        default_factory=lambda: {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": (
                        "Search query, 1-128 characters; supports site:/lang:/"
                        "after:/before: operators"
                    ),
                },
                "count": {
                    "type": "integer",
                    "description": "Number of results to return (1-50)",
                    "minimum": 1,
                    "maximum": MAX_COUNT,
                    "default": DEFAULT_COUNT,
                },
                "need_content": {
                    "type": "boolean",
                    "description": (
                        "Return full page text for each result (larger; consumes "
                        "more context). Prefer fetch_url to read a specific page."
                    ),
                    "default": False,
                },
                "ori_question": {
                    "type": "string",
                    "description": "The user's original question, helps search intent",
                },
            },
            "required": ["query"],
        }
    )
    client: WebClient | None = None
    default_count: int = DEFAULT_COUNT
    max_content_chars: int = DEFAULT_MAX_CONTENT_CHARS

    def __call__(self, params: dict[str, Any]) -> str:
        query = params.get("query")
        if not isinstance(query, str) or not query.strip():
            raise ValueError("缺少参数: query")
        if len(query) > MAX_QUERY_CHARS:
            raise ValueError(f"query 不能超过 {MAX_QUERY_CHARS} 个字符")
        count = _bounded_int(
            params.get("count", self.default_count), 1, MAX_COUNT, "count"
        )
        payload: dict[str, Any] = {
            "query": query,
            "count": count,
            "need_content": bool(params.get("need_content", False)),
        }
        ori_question = params.get("ori_question")
        if isinstance(ori_question, str) and ori_question.strip():
            payload["ori_question"] = ori_question[:MAX_QUERY_CHARS]
        results = self._backend().search(payload).get("results") or []
        return _format_results(results, self.max_content_chars)

    def _backend(self) -> WebClient:
        if self.client is None:
            raise RuntimeError("web_search 未配置（缺少 DeepSeek API key）")
        return self.client


@dataclass(kw_only=True)
class FetchUrlTool(Tool):
    name: str = "fetch_url"
    description: str = (
        "Fetch a single web page via DeepSeek and return its title and main "
        "content as Markdown. Use after web_search to read a specific result."
    )
    parameters: dict[str, Any] = field(
        default_factory=lambda: {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": (
                        "HTTP/HTTPS URL of the page to fetch (must include host, "
                        "no credentials)"
                    ),
                },
            },
            "required": ["url"],
        }
    )
    client: WebClient | None = None
    max_chars: int = DEFAULT_MAX_FETCH_CHARS

    def __call__(self, params: dict[str, Any]) -> str:
        url = params.get("url")
        _validate_url(url)
        page = self._backend().fetch(url)
        title = str(page.get("title") or "").strip()
        content = str(page.get("content") or "").strip()
        if not content:
            raise ValueError("该网页没有可提取的正文")
        header = f"# {title}\n\n" if title else ""
        return _truncate(header + content, self.max_chars)

    def _backend(self) -> WebClient:
        if self.client is None:
            raise RuntimeError("fetch_url 未配置（缺少 DeepSeek API key）")
        return self.client


def _validate_url(url: object) -> None:
    """按接口要求校验 URL：http/https、含 host、不含用户名密码、长度受限。"""
    if not isinstance(url, str) or not url.strip():
        raise ValueError("缺少参数: url")
    if len(url) > MAX_URL_CHARS:
        raise ValueError(f"url 不能超过 {MAX_URL_CHARS} 个字符")
    parsed = urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("url 必须是含 host 的 HTTP/HTTPS 地址")
    if parsed.username or parsed.password:
        raise ValueError("url 不能携带用户名或密码")


def _bounded_int(value: object, low: int, high: int, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} 必须是整数")
    if value < low or value > high:
        raise ValueError(f"{name} 必须在 {low}-{high} 之间")
    return value


def _truncate(text: str, limit: int) -> str:
    if limit <= 0 or len(text) <= limit:
        return text
    return text[:limit] + "\n...（内容已截断）"


def _format_results(results: list[dict[str, Any]], max_content_chars: int) -> str:
    if not results:
        return "未找到相关结果"
    blocks: list[str] = []
    for index, item in enumerate(results, start=1):
        lines = [f"[{index}] {item.get('title') or '(无标题)'}"]
        lines.append(f"URL: {item.get('url') or ''}")
        if item.get("date"):
            lines.append(f"日期: {item['date']}")
        summary = item.get("summary") or item.get("snippet") or ""
        if summary:
            lines.append(str(summary))
        content = item.get("content") or ""
        if content:
            lines.append("正文:\n" + _truncate(str(content), max_content_chars))
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def register_web(
    registry: ToolRegistry,
    *,
    api_key: str = "",
    base_url: str = "https://api.deepseek.com",
    timeout: float = DEFAULT_TIMEOUT,
    default_count: int = DEFAULT_COUNT,
    max_content_chars: int = DEFAULT_MAX_CONTENT_CHARS,
    max_fetch_chars: int = DEFAULT_MAX_FETCH_CHARS,
    transport: httpx.BaseTransport | None = None,
    client: WebClient | None = None,
) -> None:
    """在具备 API key（或显式注入 client）时注册网页搜索/抓取工具。

    没有 key 时**静默跳过**：既不注册、也不报错，保证未配置网页能力的环境
    （如离线测试、仅用其它 provider）里 Agent 不会看到两个必然失败的工具。
    """
    if client is None:
        if not api_key:
            return
        client = DeepSeekWebClient(
            api_key, base_url, timeout=timeout, transport=transport
        )
    registry.register(
        WebSearchTool(
            client=client,
            default_count=default_count,
            max_content_chars=max_content_chars,
        )
    )
    registry.register(FetchUrlTool(client=client, max_chars=max_fetch_chars))
