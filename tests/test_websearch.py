"""网页搜索/抓取工具的单元测试（不依赖网络）。"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from mini_agent.tools import (
    DeepSeekWebClient,
    FetchUrlTool,
    ToolRegistry,
    WebSearchTool,
    register_web,
)
from mini_agent.tools.websearch import _api_base


class FakeClient:
    """实现 WebClient 协议的假后端，记录调用参数并可注入异常/结果。"""

    def __init__(
        self,
        *,
        search_result: dict[str, Any] | None = None,
        fetch_result: dict[str, Any] | None = None,
        search_error: Exception | None = None,
        fetch_error: Exception | None = None,
    ) -> None:
        self._search_result = search_result
        self._fetch_result = fetch_result
        self._search_error = search_error
        self._fetch_error = fetch_error
        self.search_calls: list[dict[str, Any]] = []
        self.fetch_calls: list[str] = []

    def search(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.search_calls.append(payload)
        if self._search_error is not None:
            raise self._search_error
        return self._search_result or {"results": []}

    def fetch(self, url: str) -> dict[str, Any]:
        self.fetch_calls.append(url)
        if self._fetch_error is not None:
            raise self._fetch_error
        return self._fetch_result or {"title": "", "content": ""}


# ---------------------------------------------------------------- 参数校验

def test_search_requires_query() -> None:
    with pytest.raises(ValueError):
        WebSearchTool(client=FakeClient())({})


def test_search_query_too_long_raises() -> None:
    with pytest.raises(ValueError):
        WebSearchTool(client=FakeClient())({"query": "x" * 129})


def test_search_count_out_of_range_raises() -> None:
    with pytest.raises(ValueError):
        WebSearchTool(client=FakeClient())({"query": "q", "count": 51})


def test_search_count_wrong_type_raises() -> None:
    with pytest.raises(TypeError):
        WebSearchTool(client=FakeClient())({"query": "q", "count": "5"})


def test_search_without_client_raises() -> None:
    with pytest.raises(RuntimeError):
        WebSearchTool()({"query": "q"})


def test_fetch_invalid_url_raises() -> None:
    tool = FetchUrlTool(client=FakeClient())
    for bad in ("ftp://example.com", "example.com/path", "https://u:p@e.com"):
        with pytest.raises(ValueError):
            tool({"url": bad})


def test_fetch_without_client_raises() -> None:
    with pytest.raises(RuntimeError):
        FetchUrlTool()({"url": "https://example.com"})


# ---------------------------------------------------------------- 行为

def test_search_passes_payload_and_formats_results() -> None:
    client = FakeClient(
        search_result={
            "results": [
                {
                    "title": "DeepSeek V4",
                    "url": "https://example.com/a",
                    "summary": "摘要一段",
                    "snippet": "短摘要",
                    "date": "2026-06-01T00:00:00+00:00",
                }
            ]
        }
    )
    result = WebSearchTool(client=client)(
        {"query": "DeepSeek V4", "count": 3, "ori_question": "发布了吗"}
    )

    # 请求体正确
    assert client.search_calls == [
        {
            "query": "DeepSeek V4",
            "count": 3,
            "need_content": False,
            "ori_question": "发布了吗",
        }
    ]
    # 结果按 summary（优先于 snippet）格式化
    assert "DeepSeek V4" in result
    assert "https://example.com/a" in result
    assert "摘要一段" in result
    assert "短摘要" not in result


def test_search_empty_returns_message() -> None:
    client = FakeClient(search_result={"results": []})
    assert WebSearchTool(client=client)({"query": "q"}) == "未找到相关结果"


def test_search_need_content_truncates_body() -> None:
    client = FakeClient(
        search_result={
            "results": [{"title": "t", "url": "u", "content": "x" * 100}]
        }
    )
    result = WebSearchTool(client=client, max_content_chars=10)(
        {"query": "q", "need_content": True}
    )
    assert "x" * 10 in result
    assert "x" * 11 not in result
    assert "已截断" in result


def test_search_error_propagates() -> None:
    client = FakeClient(search_error=RuntimeError("boom"))
    with pytest.raises(RuntimeError, match="boom"):
        WebSearchTool(client=client)({"query": "q"})


def test_fetch_returns_title_and_markdown() -> None:
    client = FakeClient(fetch_result={"title": "标题", "content": "# 正文\n内容"})
    result = FetchUrlTool(client=client)({"url": "https://example.com/a"})
    assert client.fetch_calls == ["https://example.com/a"]
    assert result.startswith("# 标题")
    assert "内容" in result


def test_fetch_empty_content_raises() -> None:
    client = FakeClient(fetch_result={"title": "t", "content": ""})
    with pytest.raises(ValueError):
        FetchUrlTool(client=client)({"url": "https://example.com"})


def test_fetch_truncates_content() -> None:
    client = FakeClient(fetch_result={"title": "", "content": "y" * 100})
    result = FetchUrlTool(client=client, max_chars=20)({"url": "https://e.com"})
    assert "y" * 20 in result
    assert "已截断" in result


# ---------------------------------------------------------------- 注册逻辑

def test_register_web_skips_without_key() -> None:
    registry = ToolRegistry()
    register_web(registry, api_key="")
    assert "web_search" not in registry
    assert "fetch_url" not in registry


def test_register_web_registers_both_when_key_present() -> None:
    registry = ToolRegistry()
    register_web(registry, api_key="sk-test")
    assert "web_search" in registry
    assert "fetch_url" in registry


def test_register_web_with_injected_client() -> None:
    registry = ToolRegistry()
    register_web(registry, client=FakeClient())
    assert "web_search" in registry
    assert "fetch_url" in registry


# ---------------------------------------------------------------- 真实客户端

def test_api_base_strips_trailing_v1() -> None:
    assert _api_base("https://api.deepseek.com") == "https://api.deepseek.com"
    assert _api_base("https://api.deepseek.com/") == "https://api.deepseek.com"
    assert _api_base("https://api.deepseek.com/v1") == "https://api.deepseek.com"


def test_client_posts_to_correct_endpoint_with_auth() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json={"results": []})

    client = DeepSeekWebClient(
        "sk-x",
        "https://api.deepseek.com/v1",
        transport=httpx.MockTransport(handler),
    )
    client.search({"query": "q"})

    assert seen["url"] == "https://api.deepseek.com/v1/tools/search"
    assert seen["auth"] == "Bearer sk-x"


def test_client_maps_http_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            402,
            json={"error": {"message": "no balance", "param": None}},
        )

    client = DeepSeekWebClient("sk", transport=httpx.MockTransport(handler))
    with pytest.raises(RuntimeError) as exc:
        client.fetch("https://example.com")
    message = str(exc.value)
    assert "402" in message
    assert "余额" in message


def test_client_requires_api_key() -> None:
    with pytest.raises(ValueError):
        DeepSeekWebClient("")
