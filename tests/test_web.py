import json
from pathlib import Path

import pytest

from mini_agent import (
    Agent,
    AgentConfig,
    AssistantMessage,
    InMemoryHistoryStore,
    MessageDone,
    MiniAgentError,
    ModelConfig,
    ProviderConfig,
    Settings,
    TextChunk,
)
from mini_agent.core.agent import TITLE_SYSTEM_PROMPT
from mini_agent.storage import SqliteHistoryStore
from mini_agent.tools import ToolRegistry

TestClient = pytest.importorskip(
    "fastapi.testclient", reason="需要安装 web extra: uv sync --extra web"
).TestClient

from mini_agent.interfaces.web import (  # noqa: E402 - 需先 importorskip 装 web extra
    SecurityConfig,
    SessionManager,
    create_app,
)

WEB_DIR = Path(__file__).resolve().parents[1] / "web"
TEST_TOKEN = "test-token"


class EchoModel:
    """把最后一条 user 消息回显，便于验证会话隔离。"""

    def __call__(self, messages):
        last = next(m for m in reversed(messages) if m.type == "user")
        return AssistantMessage(content=f"echo:{last.content}")


class FailingModel:
    """抛可预期错误，用于验证接口层的错误映射。"""

    def __call__(self, messages):
        raise MiniAgentError("boom")


class StreamingEchoModel:
    """SSE 用例：两段增量文本 + 完整消息。"""

    def stream(self, messages):
        last = next(m for m in reversed(messages) if m.type == "user")
        text = f"echo:{last.content}"
        yield TextChunk(text="echo:")
        yield TextChunk(text=last.content)
        yield MessageDone(message=AssistantMessage(content=text))


class NamingModel:
    """标题提示返回固定标题，其余消息回显。"""

    def __init__(self, title: str = "项目结构概览") -> None:
        self.title = title

    def __call__(self, messages):
        if messages and messages[0].content == TITLE_SYSTEM_PROMPT:
            return AssistantMessage(content=self.title)
        last = next(m for m in reversed(messages) if m.type == "user")
        return AssistantMessage(content=f"echo:{last.content}")


class StreamingNamingModel(NamingModel):
    """同时支持流式回复与标题生成（可调用）。"""

    def stream(self, messages):
        last = next(m for m in reversed(messages) if m.type == "user")
        text = f"echo:{last.content}"
        yield TextChunk(text="echo:")
        yield TextChunk(text=last.content)
        yield MessageDone(message=AssistantMessage(content=text))


class FailingTitleModel:
    """标题提示抛异常，普通消息回显：验证命名失败不影响主流程。"""

    def __call__(self, messages):
        if messages and messages[0].content == TITLE_SYSTEM_PROMPT:
            raise RuntimeError("title backend down")
        last = next(m for m in reversed(messages) if m.type == "user")
        return AssistantMessage(content=f"echo:{last.content}")


class StreamingFailingTitleModel(FailingTitleModel):
    def stream(self, messages):
        last = next(m for m in reversed(messages) if m.type == "user")
        yield TextChunk(text="echo:")
        yield TextChunk(text=last.content)
        yield MessageDone(message=AssistantMessage(content=f"echo:{last.content}"))


def _parse_sse(body: str) -> list[dict]:
    prefix = "data: "
    return [
        json.loads(line[len(prefix) :])
        for line in body.splitlines()
        if line.startswith(prefix)
    ]


def _factory(model):
    def build(**kwargs):
        return Agent(
            model=model,
            tools=ToolRegistry(),
            config=AgentConfig(system_prompt="test", context_window=1000),
            history=kwargs.get("history"),
        )

    return build


@pytest.fixture
def make_client(tmp_path: Path):
    db_path = tmp_path / "sessions.db"

    def factory(model=None):
        test_model = model or EchoModel()
        manager = SessionManager(
            store=SqliteHistoryStore(db_path),
            factory=_factory(test_model),
            # 标题生成与会话解耦：这里注入同一个假模型作为“应用级标题模型”。
            title_model=test_model,
        )
        client = TestClient(
            create_app(
                manager,
                static_dir=None,
                security=SecurityConfig(token=TEST_TOKEN),
            )
        )
        client.headers["Authorization"] = f"Bearer {TEST_TOKEN}"
        return client

    return factory


def _new_session(client) -> str:
    response = client.post("/sessions")
    assert response.status_code == 201
    return response.json()["session_id"]


def test_message_round_trip(make_client) -> None:
    client = make_client()
    session_id = _new_session(client)

    response = client.post(f"/sessions/{session_id}/messages", json={"message": "hi"})

    assert response.status_code == 200
    body = response.json()
    assert body["content"] == "echo:hi"
    assert body["messages"][0]["type"] == "system"
    assert body["messages"][-1]["content"] == "echo:hi"


def test_sessions_are_isolated(make_client) -> None:
    client = make_client()
    first = _new_session(client)
    second = _new_session(client)

    client.post(f"/sessions/{first}/messages", json={"message": "alpha"})
    client.post(f"/sessions/{second}/messages", json={"message": "beta"})

    first_history = client.get(f"/sessions/{first}/messages").json()
    second_history = client.get(f"/sessions/{second}/messages").json()
    first_text = " ".join(m["content"] for m in first_history)
    second_text = " ".join(m["content"] for m in second_history)

    assert "echo:alpha" in first_text
    assert "beta" not in first_text
    assert "echo:beta" in second_text
    assert "alpha" not in second_text


def test_reset_keeps_only_system_message(make_client) -> None:
    client = make_client()
    session_id = _new_session(client)
    client.post(f"/sessions/{session_id}/messages", json={"message": "hi"})

    reset = client.post(f"/sessions/{session_id}/reset")
    history = client.get(f"/sessions/{session_id}/messages").json()

    assert reset.status_code == 204
    assert [m["type"] for m in history] == ["system"]


def test_history_survives_new_manager(make_client) -> None:
    first_client = make_client()
    session_id = _new_session(first_client)
    first_client.post(f"/sessions/{session_id}/messages", json={"message": "first"})

    # 新 store / manager 实例读同一个 SQLite 文件。
    second_client = make_client()
    history = second_client.get(f"/sessions/{session_id}/messages").json()

    assert "echo:first" in [m["content"] for m in history]


def test_unknown_session_returns_fresh_context(make_client) -> None:
    client = make_client()
    history = client.get("/sessions/never-used/messages").json()
    assert [m["type"] for m in history] == ["system"]


def test_created_session_is_listed_immediately(make_client) -> None:
    client = make_client()
    session_id = _new_session(client)

    listing = client.get("/sessions").json()
    entry = next((it for it in listing if it["session_id"] == session_id), None)
    assert entry is not None
    assert entry["title"] is None


def test_created_empty_session_survives_new_manager(make_client) -> None:
    first_client = make_client()
    session_id = _new_session(first_client)

    # 新 store / manager 实例读同一个 SQLite 文件：空会话也应还在列表里。
    second_client = make_client()
    listing = second_client.get("/sessions").json()
    assert any(it["session_id"] == session_id for it in listing)


def test_new_session_replaces_empty_previous(make_client) -> None:
    client = make_client()
    first = _new_session(client)

    response = client.post(f"/sessions?replaces={first}")
    assert response.status_code == 201
    new_id = response.json()["session_id"]

    ids = {it["session_id"] for it in client.get("/sessions").json()}
    assert first not in ids
    assert new_id in ids


def test_new_session_keeps_nonempty_previous(make_client) -> None:
    client = make_client()
    first = _new_session(client)
    client.post(f"/sessions/{first}/messages", json={"message": "hi"})

    response = client.post(f"/sessions?replaces={first}")
    new_id = response.json()["session_id"]

    ids = {it["session_id"] for it in client.get("/sessions").json()}
    assert first in ids
    assert new_id in ids


def test_empty_message_is_rejected(make_client) -> None:
    client = make_client()
    session_id = _new_session(client)
    response = client.post(f"/sessions/{session_id}/messages", json={"message": ""})
    assert response.status_code == 422


def test_model_error_maps_to_400(make_client) -> None:
    client = make_client(FailingModel())
    session_id = _new_session(client)

    response = client.post(f"/sessions/{session_id}/messages", json={"message": "boom"})

    assert response.status_code == 400
    assert "boom" in response.json()["detail"]


def test_stream_endpoint_pushes_incremental_text(make_client) -> None:
    client = make_client(StreamingEchoModel())
    session_id = _new_session(client)

    response = client.post(
        f"/sessions/{session_id}/messages/stream", json={"message": "hi"}
    )

    assert response.status_code == 200
    events = _parse_sse(response.text)
    assert [e["type"] for e in events] == ["text", "text", "done"]
    assert "".join(e["text"] for e in events if e["type"] == "text") == "echo:hi"
    assert events[-1]["usage"]["tokens"] > 0
    assert events[-1]["usage"]["limit"] > 0

    history = client.get(f"/sessions/{session_id}/messages").json()
    assert "echo:hi" in [m["content"] for m in history]


def test_stream_endpoint_reports_error_event(make_client) -> None:
    client = make_client(FailingModel())
    session_id = _new_session(client)

    response = client.post(
        f"/sessions/{session_id}/messages/stream", json={"message": "boom"}
    )

    assert response.status_code == 200
    events = _parse_sse(response.text)
    assert events[-1]["type"] == "error"
    assert "boom" in events[-1]["detail"]


def test_serves_static_frontend(tmp_path: Path) -> None:
    manager = SessionManager(
        store=SqliteHistoryStore(tmp_path / "sessions.db"),
        factory=_factory(EchoModel()),
    )
    client = TestClient(
        create_app(
            manager, static_dir=WEB_DIR, security=SecurityConfig(token=TEST_TOKEN)
        )
    )
    client.headers["Authorization"] = f"Bearer {TEST_TOKEN}"

    index = client.get("/")
    assert index.status_code == 200
    assert index.headers["content-type"].startswith("text/html")
    assert 'id="messages"' in index.text
    # 前端热改后浏览器要能拿到最新资源：静态响应应带 no-cache（强制条件校验）。
    assert index.headers.get("cache-control") == "no-cache"

    # vendor 的渲染库（KaTeX / highlight.js）应随前端一起对外提供。
    assert 'src="vendor/katex/katex.min.js"' in index.text
    assert 'src="vendor/highlight/highlight.min.js"' in index.text
    assert client.get("/vendor/katex/katex.min.js").status_code == 200
    assert client.get("/vendor/highlight/highlight.min.js").status_code == 200

    script = client.get("/js/main.js")
    assert script.status_code == 200
    assert "javascript" in script.headers["content-type"]
    assert script.headers.get("cache-control") == "no-cache"

    # 静态挂载不能遮住 API 路由。
    assert client.post("/sessions").status_code == 201


def test_default_static_dir_is_auto_detected() -> None:
    from mini_agent.interfaces.web.app import default_static_dir

    resolved = default_static_dir()
    assert resolved is not None
    assert (resolved / "index.html").is_file()
    assert (resolved / "js" / "main.js").is_file()


def test_create_app_serves_frontend_without_explicit_static_dir(
    tmp_path: Path,
) -> None:
    manager = SessionManager(
        store=SqliteHistoryStore(tmp_path / "sessions.db"),
        factory=_factory(EchoModel()),
    )
    # 不传 static_dir：应自动定位内置/仓库内的前端并挂载。
    client = TestClient(create_app(manager, security=SecurityConfig(token=TEST_TOKEN)))
    client.headers["Authorization"] = f"Bearer {TEST_TOKEN}"

    index = client.get("/")
    assert index.status_code == 200
    assert 'id="messages"' in index.text
    assert client.post("/sessions").status_code == 201


def test_context_endpoint_reports_usage(make_client) -> None:
    client = make_client()
    session_id = _new_session(client)
    client.post(f"/sessions/{session_id}/messages", json={"message": "hi"})

    response = client.get(f"/sessions/{session_id}/context")

    assert response.status_code == 200
    body = response.json()
    assert body["tokens"] > 0
    assert body["limit"] > 0
    assert body["percent"] > 0


def test_settings_endpoint_updates_reasoning(make_client) -> None:
    client = make_client()
    session_id = _new_session(client)

    initial = client.get(f"/sessions/{session_id}/settings").json()
    assert initial["reasoning_effort"] is None

    updated = client.patch(
        f"/sessions/{session_id}/settings", json={"reasoning_effort": "high"}
    )
    assert updated.status_code == 200
    assert updated.json()["reasoning_effort"] == "high"

    reset = client.patch(
        f"/sessions/{session_id}/settings", json={"reasoning_effort": None}
    )
    assert reset.json()["reasoning_effort"] is None


def test_settings_endpoint_rejects_invalid_effort(make_client) -> None:
    client = make_client()
    session_id = _new_session(client)

    response = client.patch(
        f"/sessions/{session_id}/settings", json={"reasoning_effort": "extreme"}
    )

    assert response.status_code == 400


def _settings_with_providers(context_window: int = 2000) -> Settings:
    deepseek = ProviderConfig(
        name="deepseek", base_url="https://api.deepseek.com", api_key="sk-deepseek"
    )
    return Settings(
        model=ModelConfig(model_name="deepseek-flash", provider=deepseek),
        agent=AgentConfig(system_prompt="test", context_window=context_window),
        context_window_explicit=True,
        available_providers={
            "deepseek": deepseek,
            "openai": ProviderConfig(
                name="openai", base_url="https://api.openai.com/v1", api_key="sk-openai"
            ),
            "broken": ProviderConfig(name="broken", base_url="https://x", api_key=""),
        },
    )


def _client_with_settings(tmp_path: Path, settings: Settings):
    manager = SessionManager(
        store=SqliteHistoryStore(tmp_path / "sessions.db"),
        settings=settings,
        factory=_factory(EchoModel()),
    )
    client = TestClient(
        create_app(manager, static_dir=None, security=SecurityConfig(token=TEST_TOKEN))
    )
    client.headers["Authorization"] = f"Bearer {TEST_TOKEN}"
    return client


def test_settings_reports_providers_without_leaking_keys(tmp_path: Path) -> None:
    client = _client_with_settings(tmp_path, _settings_with_providers())
    session_id = _new_session(client)

    body = client.get(f"/sessions/{session_id}/settings").json()

    names = {item["name"] for item in body["available_providers"]}
    assert {"deepseek", "openai", "broken"} <= names
    assert all("api_key" not in item for item in body["available_providers"])
    broken = next(p for p in body["available_providers"] if p["name"] == "broken")
    assert broken["has_key"] is False


def test_settings_switches_model_and_updates_window(tmp_path: Path) -> None:
    settings = _settings_with_providers(context_window=2000)
    client = _client_with_settings(tmp_path, settings)
    session_id = _new_session(client)

    response = client.patch(
        f"/sessions/{session_id}/settings",
        json={"provider": "openai", "model": "gpt-4o"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["model"] == "gpt-4o"
    assert body["provider"] == "openai"
    assert body["context_window"] == 2000
    # 再次读取设置应回显新模型。
    again = client.get(f"/sessions/{session_id}/settings").json()
    assert again["model"] == "gpt-4o"


def test_settings_rejects_unknown_or_keyless_provider(tmp_path: Path) -> None:
    client = _client_with_settings(tmp_path, _settings_with_providers())
    session_id = _new_session(client)

    unknown = client.patch(
        f"/sessions/{session_id}/settings",
        json={"provider": "nope", "model": "x"},
    )
    assert unknown.status_code == 400

    keyless = client.patch(
        f"/sessions/{session_id}/settings",
        json={"provider": "broken", "model": "x"},
    )
    assert keyless.status_code == 400


def test_model_switch_requires_server_config(make_client) -> None:
    client = make_client()
    session_id = _new_session(client)

    response = client.patch(
        f"/sessions/{session_id}/settings",
        json={"provider": "deepseek", "model": "deepseek-flash"},
    )

    assert response.status_code == 400


def test_compact_endpoint_summarizes_older_turns(make_client) -> None:
    client = make_client()
    session_id = _new_session(client)
    for index in range(5):
        client.post(
            f"/sessions/{session_id}/messages", json={"message": f"turn {index}"}
        )

    response = client.post(f"/sessions/{session_id}/compact")

    assert response.status_code == 200
    body = response.json()
    assert body["compacted"] is True
    assert body["summarized_turns"] == 1
    assert body["kept_turns"] == 4
    assert body["after"]["tokens"] > 0
    assert any(message["type"] == "summary" for message in body["messages"])

    history = client.get(f"/sessions/{session_id}/messages").json()
    assert any(message["type"] == "summary" for message in history)


def test_compact_endpoint_is_noop_with_few_turns(make_client) -> None:
    client = make_client()
    session_id = _new_session(client)
    client.post(f"/sessions/{session_id}/messages", json={"message": "hi"})

    response = client.post(f"/sessions/{session_id}/compact")

    assert response.status_code == 200
    body = response.json()
    assert body["compacted"] is False
    assert not any(message["type"] == "summary" for message in body["messages"])


def test_first_message_generates_title(make_client) -> None:
    client = make_client(NamingModel("项目结构概览"))
    session_id = _new_session(client)

    body = client.post(
        f"/sessions/{session_id}/messages", json={"message": "看看项目结构"}
    ).json()

    assert body["title"] == "项目结构概览"
    assert client.get(f"/sessions/{session_id}").json()["title"] == "项目结构概览"

    listing = client.get("/sessions").json()
    entry = next(item for item in listing if item["session_id"] == session_id)
    assert entry["title"] == "项目结构概览"


def test_title_stays_stable_across_turns(make_client) -> None:
    client = make_client(NamingModel("第一标题"))
    session_id = _new_session(client)

    first = client.post(
        f"/sessions/{session_id}/messages", json={"message": "第一句"}
    ).json()
    second = client.post(
        f"/sessions/{session_id}/messages", json={"message": "第二句"}
    ).json()

    assert first["title"] == "第一标题"
    assert second["title"] == "第一标题"


def test_manual_and_regenerated_title(make_client) -> None:
    client = make_client(NamingModel("自动标题"))
    session_id = _new_session(client)
    client.post(f"/sessions/{session_id}/messages", json={"message": "hi"})

    put = client.put(f"/sessions/{session_id}/title", json={"title": "手动标题"})
    assert put.status_code == 200
    assert put.json()["title"] == "手动标题"
    assert client.get(f"/sessions/{session_id}").json()["title"] == "手动标题"

    regen = client.post(f"/sessions/{session_id}/title")
    assert regen.status_code == 200
    assert regen.json()["title"] == "自动标题"


def test_empty_manual_title_is_rejected(make_client) -> None:
    client = make_client()
    session_id = _new_session(client)

    response = client.put(f"/sessions/{session_id}/title", json={"title": "   "})

    assert response.status_code == 400


def test_generate_title_without_user_message_fails(make_client) -> None:
    client = make_client()
    session_id = _new_session(client)

    response = client.post(f"/sessions/{session_id}/title")

    assert response.status_code == 400


def test_stream_emits_title_after_done_via_background(make_client) -> None:
    """流在 done 就结束（不再有 title 事件），标题后台生成后可通过查询取回。"""
    import time

    client = make_client(StreamingNamingModel("流式标题"))
    session_id = _new_session(client)

    response = client.post(
        f"/sessions/{session_id}/messages/stream", json={"message": "hi"}
    )

    events = _parse_sse(response.text)
    # done 之后流即关闭，没有 title 事件；done 带 title_pending 提示前端轮询。
    assert [e["type"] for e in events] == ["text", "text", "done"]
    assert events[-1]["title_pending"] is True

    # 标题由后台线程生成并落盘：轮询等待其出现。
    title = None
    for _ in range(200):
        title = client.get(f"/sessions/{session_id}").json()["title"]
        if title:
            break
        time.sleep(0.02)
    assert title == "流式标题"


def test_stream_done_event_does_not_carry_title(make_client) -> None:
    client = make_client(StreamingNamingModel("流式标题"))
    session_id = _new_session(client)

    response = client.post(
        f"/sessions/{session_id}/messages/stream", json={"message": "hi"}
    )

    events = _parse_sse(response.text)
    done = next(e for e in events if e["type"] == "done")
    assert "title" not in done
    # done 只携带“是否需要生成标题”的提示，不携带标题本身。
    assert done.get("title_pending") is True


def test_title_generation_failure_does_not_break_turn(make_client) -> None:
    client = make_client(FailingTitleModel())
    session_id = _new_session(client)

    body = client.post(
        f"/sessions/{session_id}/messages", json={"message": "hi"}
    ).json()

    assert body["content"] == "echo:hi"
    assert body["title"] is None
    # 主流程不受影响：历史仍然落盘。
    messages = client.get(f"/sessions/{session_id}/messages").json()
    assert any(message["type"] == "assistant" for message in messages)


def test_stream_title_failure_still_emits_done(make_client) -> None:
    client = make_client(StreamingFailingTitleModel())
    session_id = _new_session(client)

    response = client.post(
        f"/sessions/{session_id}/messages/stream", json={"message": "hi"}
    )

    events = _parse_sse(response.text)
    types = [e["type"] for e in events]
    assert "done" in types
    assert "title" not in types
    messages = client.get(f"/sessions/{session_id}/messages").json()
    assert any(message["type"] == "assistant" for message in messages)


def test_set_title_on_unknown_session_returns_404(make_client) -> None:
    client = make_client()

    response = client.put("/sessions/does-not-exist/title", json={"title": "幽灵标题"})

    assert response.status_code == 404
    # 不应因此冒出幽灵会话。
    listing = client.get("/sessions").json()
    assert all(item["session_id"] != "does-not-exist" for item in listing)


def test_delete_session_removes_it(make_client) -> None:
    client = make_client()
    session_id = _new_session(client)
    client.post(f"/sessions/{session_id}/messages", json={"message": "hi"})

    response = client.delete(f"/sessions/{session_id}")

    assert response.status_code == 204
    listing = client.get("/sessions").json()
    assert all(item["session_id"] != session_id for item in listing)
    # 删除后再次访问应按全新会话恢复（仅 system 消息）。
    history = client.get(f"/sessions/{session_id}/messages").json()
    assert [m["type"] for m in history] == ["system"]


def test_delete_unknown_session_returns_404(make_client) -> None:
    client = make_client()

    response = client.delete("/sessions/does-not-exist")

    assert response.status_code == 404


# --------------------------------------------------------------------------- #
# Web 安全：一次性 token 鉴权 + Host/Origin/CSRF/体积/限流
# --------------------------------------------------------------------------- #


def _secure_client(tmp_path: Path, *, auth: bool = True, model=None, **cfg):
    manager = SessionManager(
        store=SqliteHistoryStore(tmp_path / "sessions.db"),
        factory=_factory(model or EchoModel()),
    )
    app = create_app(
        manager,
        static_dir=None,
        security=SecurityConfig(token=TEST_TOKEN, **cfg),
    )
    client = TestClient(app)
    if auth:
        client.headers["Authorization"] = f"Bearer {TEST_TOKEN}"
    return client


def test_api_requires_token(tmp_path: Path) -> None:
    client = _secure_client(tmp_path, auth=False)
    assert client.get("/sessions").status_code == 401
    assert client.post("/sessions").status_code == 401
    # 未授权不应产生副作用
    assert client.get("/sessions").status_code == 401


def test_api_rejects_wrong_token(tmp_path: Path) -> None:
    client = _secure_client(tmp_path, auth=False)
    client.headers["Authorization"] = "Bearer not-the-token"
    assert client.get("/sessions").status_code == 401


def test_valid_token_allows_api(tmp_path: Path) -> None:
    client = _secure_client(tmp_path)
    assert client.get("/sessions").status_code == 200
    assert client.post("/sessions").status_code == 201


def test_static_is_public_but_api_is_not(tmp_path: Path) -> None:
    manager = SessionManager(
        store=SqliteHistoryStore(tmp_path / "sessions.db"),
        factory=_factory(EchoModel()),
    )
    client = TestClient(
        create_app(
            manager, static_dir=WEB_DIR, security=SecurityConfig(token=TEST_TOKEN)
        )
    )
    # 静态页无需 token 即可加载（前端随后用地址里的 token 自举）。
    assert client.get("/").status_code == 200
    # 但 API 仍然要 token。
    assert client.get("/sessions").status_code == 401


def test_bodyless_write_allowed(tmp_path: Path) -> None:
    # 无 body 的 POST /sessions 不应被 JSON 规则误伤。
    client = _secure_client(tmp_path)
    assert client.post("/sessions").status_code == 201


def test_write_with_form_content_type_rejected(tmp_path: Path) -> None:
    client = _secure_client(tmp_path)
    session_id = _new_session(client)
    # 模拟跨站表单提交（带 body、非 JSON）→ 415，挡 CSRF。
    response = client.post(
        f"/sessions/{session_id}/messages",
        content="message=hi",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert response.status_code == 415


def test_origin_check_blocks_cross_site(tmp_path: Path) -> None:
    client = _secure_client(tmp_path, allowed_origins=("http://127.0.0.1:8000",))
    response = client.post("/sessions", headers={"Origin": "http://evil.example"})
    assert response.status_code == 403
    # 同源 Origin 放行。
    ok = client.post("/sessions", headers={"Origin": "http://127.0.0.1:8000"})
    assert ok.status_code == 201


def test_host_check_blocks_foreign_host(tmp_path: Path) -> None:
    # TestClient 默认 Host 是 testserver，不在允许列表 → 403（挡 DNS rebinding）。
    client = _secure_client(tmp_path, allowed_hosts=("127.0.0.1:8000",))
    assert client.get("/sessions").status_code == 403


def test_oversized_body_rejected(tmp_path: Path) -> None:
    client = _secure_client(tmp_path, max_body=10)
    response = client.post("/sessions/demo/messages", json={"message": "x" * 100})
    assert response.status_code == 413


def test_security_headers_present(tmp_path: Path) -> None:
    client = _secure_client(tmp_path)
    response = client.get("/sessions")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert "content-security-policy" in response.headers


def test_rate_limit_blocks_after_threshold(tmp_path: Path) -> None:
    client = _secure_client(tmp_path, rate_limit=3, rate_window=60)
    assert client.get("/sessions").status_code == 200
    assert client.get("/sessions").status_code == 200
    assert client.get("/sessions").status_code == 200
    # 第四个受保护请求被限流。
    assert client.get("/sessions").status_code == 429


def test_message_length_limit_rejected(make_client) -> None:
    client = make_client()
    session_id = _new_session(client)
    response = client.post(
        f"/sessions/{session_id}/messages", json={"message": "x" * 100_001}
    )
    assert response.status_code == 422


# --------------------------------------------------------------------------- #
# 粘贴图片：多模态消息
# --------------------------------------------------------------------------- #


def test_message_with_images_persists_attachments(make_client) -> None:
    client = make_client()
    session_id = _new_session(client)

    response = client.post(
        f"/sessions/{session_id}/messages",
        json={
            "message": "看图",
            "images": [{"media_type": "image/png", "data": "AAAA"}],
        },
    )

    assert response.status_code == 200
    history = client.get(f"/sessions/{session_id}/messages").json()
    user = next(m for m in history if m["type"] == "user")
    assert user["content"] == "看图"
    assert user["attachments"] == [{"media_type": "image/png", "data": "AAAA"}]


def test_image_only_message_is_accepted(make_client) -> None:
    client = make_client()
    session_id = _new_session(client)

    response = client.post(
        f"/sessions/{session_id}/messages",
        json={"message": "", "images": [{"media_type": "image/jpeg", "data": "QQ"}]},
    )

    assert response.status_code == 200
    history = client.get(f"/sessions/{session_id}/messages").json()
    user = next(m for m in history if m["type"] == "user")
    assert user["content"] == ""
    assert len(user["attachments"]) == 1


def test_stream_message_with_images_is_persisted(make_client) -> None:
    client = make_client(StreamingEchoModel())
    session_id = _new_session(client)

    response = client.post(
        f"/sessions/{session_id}/messages/stream",
        json={"message": "看图", "images": [{"media_type": "image/png", "data": "AA"}]},
    )

    assert response.status_code == 200
    history = client.get(f"/sessions/{session_id}/messages").json()
    user = next(m for m in history if m["type"] == "user")
    assert user["attachments"][0]["data"] == "AA"


def test_invalid_image_type_rejected(make_client) -> None:
    client = make_client()
    session_id = _new_session(client)

    response = client.post(
        f"/sessions/{session_id}/messages",
        json={
            "message": "x",
            "images": [{"media_type": "image/svg+xml", "data": "AA"}],
        },
    )

    assert response.status_code == 400


def test_too_many_images_rejected(make_client) -> None:
    client = make_client()
    session_id = _new_session(client)

    response = client.post(
        f"/sessions/{session_id}/messages",
        json={
            "message": "x",
            "images": [{"media_type": "image/png", "data": "AA"}] * 20,
        },
    )

    assert response.status_code == 400


def test_stream_disconnect_closes_sync_generator(monkeypatch) -> None:
    """客户端断开（停止按钮）时必须关闭底层同步生成器，否则会话锁会泄漏。

    Starlette 的 ``iterate_in_threadpool`` 不会关闭被包裹的同步迭代器；本用例
    验证 ``_stream_sse`` 在消费端被取消时会置位停止标志并让后台生成器收尾。
    """
    import asyncio

    from mini_agent.interfaces.web import app as app_module

    closed = {"value": False}

    def fake_sse(session_id, session, manager, message, attachments=None, cancel=None):
        try:
            yield 'data: {"type": "text", "text": "a"}\n\n'
            # 模拟一个耗时步骤：持续轮询取消令牌，直到消费端断开。
            for _ in range(500):
                if cancel is not None and cancel.is_cancelled():
                    return
                import time as _time

                _time.sleep(0.002)
            yield 'data: {"type": "text", "text": "b"}\n\n'
        finally:
            closed["value"] = True

    monkeypatch.setattr(app_module, "_sse_events", fake_sse)

    async def run() -> None:
        gen = app_module._stream_sse("sid", None, None, "hi")
        first = await gen.__anext__()
        assert '"a"' in first
        await gen.aclose()  # 模拟浏览器断开 / 点停止
        for _ in range(500):
            if closed["value"]:
                break
            await asyncio.sleep(0.002)

    asyncio.run(run())
    assert closed["value"] is True


def test_stream_disconnect_releases_session_lock(tmp_path: Path) -> None:
    """断开后必须释放该会话的锁：用可被 abort() 解除阻塞的模型验证真机路径。"""
    import asyncio
    import threading
    import time

    from mini_agent.interfaces.web import app as app_module

    release = threading.Event()

    class _BlockingAbortModel:
        def abort(self) -> None:
            release.set()

        def stream(self, messages):
            yield TextChunk(text="a")
            release.wait(timeout=10)
            yield TextChunk(text="b")
            yield MessageDone(message=AssistantMessage(content="ab"))

    def factory(**kwargs):
        return Agent(
            model=_BlockingAbortModel(),
            tools=ToolRegistry(),
            config=AgentConfig(system_prompt="t", context_window=1000),
            history=kwargs.get("history"),
        )

    manager = SessionManager(store=InMemoryHistoryStore(), factory=factory)
    session = manager.get("sid")

    async def run() -> None:
        gen = app_module._stream_sse("sid", session, manager, "hi")
        first = await gen.__anext__()
        assert '"a"' in first
        await gen.aclose()  # 模拟浏览器断开 / 点停止

    asyncio.run(run())

    for _ in range(500):
        if not session.lock.locked():
            break
        time.sleep(0.01)
    assert session.lock.locked() is False


def test_read_endpoints_not_blocked_by_generation_lock(make_client) -> None:
    """生成期间（会话锁被占）读取历史/用量/设置应立即返回，而不是等到整轮结束。"""
    import threading
    import time

    client = make_client()
    session_id = _new_session(client)
    client.post(f"/sessions/{session_id}/messages", json={"message": "hi"})

    manager = client.app.state.sessions
    session = manager.get(session_id)

    held = threading.Event()
    release = threading.Event()

    def holder() -> None:
        with session.lock:
            held.set()
            release.wait(timeout=5)

    thread = threading.Thread(target=holder)
    thread.start()
    assert held.wait(2)
    try:
        start = time.monotonic()
        history = client.get(f"/sessions/{session_id}/messages")
        context = client.get(f"/sessions/{session_id}/context")
        settings = client.get(f"/sessions/{session_id}/settings")
        elapsed = time.monotonic() - start
    finally:
        release.set()
        thread.join()

    assert history.status_code == 200
    assert context.status_code == 200
    assert settings.status_code == 200
    assert elapsed < 1.0  # 远小于 holder 线程持锁的时间，证明没有被阻塞


class _IsolatedTitleModel:
    """记录被调用次数，用于验证标题走的是独立模型而非 Agent 的模型。"""

    def __init__(self, title: str) -> None:
        self.title = title
        self.calls = 0

    def __call__(self, messages):
        self.calls += 1
        return AssistantMessage(content=self.title)


def test_ensure_title_isolated_uses_separate_model() -> None:
    """标题生成只消费首条用户消息 + 独立的标题模型，不依赖 Agent 的模型/历史。"""
    isolated = _IsolatedTitleModel("隔离标题")

    def factory(**kwargs):
        return Agent(
            model=EchoModel(),
            tools=ToolRegistry(),
            config=AgentConfig(system_prompt="t", context_window=1000),
            history=kwargs.get("history"),
        )

    manager = SessionManager(
        store=InMemoryHistoryStore(), factory=factory, title_model=isolated
    )
    session = manager.get("s1")
    session.agent.run("你好")

    # 只传 session_id + 首条用户消息（不需要 agent / provider / model）。
    title = manager.ensure_title_isolated("s1", session.agent.first_user_text())

    assert title == "隔离标题"
    assert isolated.calls == 1
    assert manager.get_title("s1") == "隔离标题"
    # 已有标题时不再重复生成。
    assert (
        manager.ensure_title_isolated("s1", session.agent.first_user_text())
        == "隔离标题"
    )
    assert isolated.calls == 1


def test_regenerate_last_answer_rewinds_and_reruns(make_client) -> None:
    client = make_client()
    session_id = _new_session(client)
    client.post(f"/sessions/{session_id}/messages", json={"message": "hi"})

    response = client.post(f"/sessions/{session_id}/regenerate")

    assert response.status_code == 200
    assert response.json()["content"] == "echo:hi"
    history = client.get(f"/sessions/{session_id}/messages").json()
    # 回退旧回合后重跑，不产生重复的 user / assistant 消息。
    assert [m["type"] for m in history] == ["system", "user", "assistant"]
    assert [m["content"] for m in history] == ["test", "hi", "echo:hi"]


def test_regenerate_with_message_edits_last_user_message(make_client) -> None:
    client = make_client()
    session_id = _new_session(client)
    client.post(f"/sessions/{session_id}/messages", json={"message": "hi"})

    response = client.post(
        f"/sessions/{session_id}/regenerate", json={"message": "hello again"}
    )

    assert response.status_code == 200
    assert response.json()["content"] == "echo:hello again"
    history = client.get(f"/sessions/{session_id}/messages").json()
    assert [m["type"] for m in history] == ["system", "user", "assistant"]
    assert [m["content"] for m in history] == [
        "test",
        "hello again",
        "echo:hello again",
    ]


def test_regenerate_without_user_message_is_400(make_client) -> None:
    client = make_client()
    session_id = _new_session(client)

    response = client.post(f"/sessions/{session_id}/regenerate")

    assert response.status_code == 400


def test_regenerate_stream_rewinds_and_streams(make_client) -> None:
    client = make_client(StreamingEchoModel())
    session_id = _new_session(client)
    client.post(f"/sessions/{session_id}/messages/stream", json={"message": "hi"})

    response = client.post(f"/sessions/{session_id}/regenerate/stream", json={})

    assert response.status_code == 200
    events = _parse_sse(response.text)
    text = "".join(e.get("text", "") for e in events if e["type"] == "text")
    assert text == "echo:hi"
    assert events[-1]["type"] == "done"
    history = client.get(f"/sessions/{session_id}/messages").json()
    assert [m["type"] for m in history] == ["system", "user", "assistant"]


def test_regenerate_stream_with_message_edits_last_user_message(make_client) -> None:
    client = make_client(StreamingEchoModel())
    session_id = _new_session(client)
    client.post(f"/sessions/{session_id}/messages/stream", json={"message": "hi"})

    response = client.post(
        f"/sessions/{session_id}/regenerate/stream", json={"message": "new text"}
    )

    assert response.status_code == 200
    events = _parse_sse(response.text)
    assert (
        "".join(e.get("text", "") for e in events if e["type"] == "text")
        == "echo:new text"
    )
    history = client.get(f"/sessions/{session_id}/messages").json()
    assert history[-2]["content"] == "new text"


def test_regenerate_failure_restores_history(make_client) -> None:
    class FlakyModel:
        def __init__(self) -> None:
            self.calls = 0

        def __call__(self, messages):
            self.calls += 1
            if self.calls == 1:
                last = next(m for m in reversed(messages) if m.type == "user")
                return AssistantMessage(content=f"echo:{last.content}")
            raise MiniAgentError("regen boom")

    client = make_client(FlakyModel())
    session_id = _new_session(client)
    client.post(f"/sessions/{session_id}/messages", json={"message": "hi"})

    response = client.post(f"/sessions/{session_id}/regenerate")

    assert response.status_code == 400
    history = client.get(f"/sessions/{session_id}/messages").json()
    assert [m["content"] for m in history] == ["test", "hi", "echo:hi"]


def test_regenerate_stream_failure_restores_history(make_client) -> None:
    class FlakyStreamModel:
        def __init__(self) -> None:
            self.calls = 0

        def stream(self, messages):
            self.calls += 1
            if self.calls == 1:
                yield TextChunk(text="ok")
                yield MessageDone(message=AssistantMessage(content="ok"))
                return
            raise MiniAgentError("stream boom")

    client = make_client(FlakyStreamModel())
    session_id = _new_session(client)
    client.post(f"/sessions/{session_id}/messages/stream", json={"message": "hi"})

    response = client.post(f"/sessions/{session_id}/regenerate/stream", json={})

    assert response.status_code == 200
    events = _parse_sse(response.text)
    assert events[-1]["type"] == "error"
    assert "stream boom" in events[-1]["detail"]
    history = client.get(f"/sessions/{session_id}/messages").json()
    assert [m["content"] for m in history] == ["test", "hi", "ok"]
