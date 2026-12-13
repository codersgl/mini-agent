import json
from pathlib import Path

import pytest

from mini_agent import (
    Agent,
    AgentConfig,
    AssistantMessage,
    MessageDone,
    MiniAgentError,
    TextChunk,
)
from mini_agent.storage import SqliteHistoryStore
from mini_agent.tools import ToolRegistry

TestClient = pytest.importorskip(
    "fastapi.testclient", reason="需要安装 web extra: uv sync --extra web"
).TestClient

from mini_agent.interfaces.web import SessionManager, create_app

WEB_DIR = Path(__file__).resolve().parents[1] / "web"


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
        manager = SessionManager(
            store=SqliteHistoryStore(db_path),
            factory=_factory(model or EchoModel()),
        )
        return TestClient(create_app(manager, static_dir=None))

    return factory


def _new_session(client) -> str:
    response = client.post("/sessions")
    assert response.status_code == 201
    return response.json()["session_id"]


def test_message_round_trip(make_client) -> None:
    client = make_client()
    session_id = _new_session(client)

    response = client.post(
        f"/sessions/{session_id}/messages", json={"message": "hi"}
    )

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


def test_empty_message_is_rejected(make_client) -> None:
    client = make_client()
    session_id = _new_session(client)
    response = client.post(f"/sessions/{session_id}/messages", json={"message": ""})
    assert response.status_code == 422


def test_model_error_maps_to_400(make_client) -> None:
    client = make_client(FailingModel())
    session_id = _new_session(client)

    response = client.post(
        f"/sessions/{session_id}/messages", json={"message": "boom"}
    )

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
    client = TestClient(create_app(manager, static_dir=WEB_DIR))

    index = client.get("/")
    assert index.status_code == 200
    assert index.headers["content-type"].startswith("text/html")
    assert 'id="messages"' in index.text

    script = client.get("/js/main.js")
    assert script.status_code == 200
    assert "javascript" in script.headers["content-type"]

    # 静态挂载不能遮住 API 路由。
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
