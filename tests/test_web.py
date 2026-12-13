import json
import tempfile
import unittest
from pathlib import Path

from mini_agent import (
    Agent,
    AgentConfig,
    AssistantMessage,
    MessageDone,
    TextChunk,
    ToolRequest,
)
from mini_agent.storage import SqliteHistoryStore
from mini_agent.tools import ToolRegistry

try:
    from fastapi.testclient import TestClient

    from mini_agent.interfaces.web import SessionManager, create_app
except ImportError:  # web extra 未安装时跳过整个用例集
    TestClient = None


class EchoModel:
    """把最后一条 user 消息回显，便于验证会话隔离。"""

    def __call__(self, messages):
        last = next(m for m in reversed(messages) if m.type == "user")
        return AssistantMessage(content=f"echo:{last.content}")


class LoopingModel:
    """永远发起工具调用，用于触发 MaxStepsExceeded。"""

    def __call__(self, messages):
        return AssistantMessage(
            content="",
            tool_calls=[
                ToolRequest(id="call_1", tool_name="echo", params={"text": "x"})
            ],
        )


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


def _factory(model, max_step: int = 4):
    def build(**kwargs):
        return Agent(
            model=model,
            tools=ToolRegistry(),
            config=AgentConfig(max_step=max_step, system_prompt="test"),
            history=kwargs.get("history"),
        )

    return build


@unittest.skipIf(
    TestClient is None, "需要安装 web extra: uv sync --extra web --extra dev"
)
class WebAppTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "sessions.db"

    def _client(self, model=None, max_step: int = 4) -> "TestClient":
        manager = SessionManager(
            store=SqliteHistoryStore(self.db),
            factory=_factory(model or EchoModel(), max_step),
        )
        return TestClient(create_app(manager, static_dir=None))

    def _new_session(self, client) -> str:
        response = client.post("/sessions")
        self.assertEqual(response.status_code, 201)
        return response.json()["session_id"]

    def test_message_round_trip(self) -> None:
        client = self._client()
        session_id = self._new_session(client)

        response = client.post(
            f"/sessions/{session_id}/messages", json={"message": "hi"}
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["content"], "echo:hi")
        self.assertEqual(body["messages"][0]["type"], "system")
        self.assertEqual(body["messages"][-1]["content"], "echo:hi")

    def test_sessions_are_isolated(self) -> None:
        client = self._client()
        first = self._new_session(client)
        second = self._new_session(client)

        client.post(f"/sessions/{first}/messages", json={"message": "alpha"})
        client.post(f"/sessions/{second}/messages", json={"message": "beta"})

        first_history = client.get(f"/sessions/{first}/messages").json()
        second_history = client.get(f"/sessions/{second}/messages").json()
        first_text = " ".join(m["content"] for m in first_history)
        second_text = " ".join(m["content"] for m in second_history)

        self.assertIn("echo:alpha", first_text)
        self.assertNotIn("beta", first_text)
        self.assertIn("echo:beta", second_text)
        self.assertNotIn("alpha", second_text)

    def test_reset_keeps_only_system_message(self) -> None:
        client = self._client()
        session_id = self._new_session(client)
        client.post(f"/sessions/{session_id}/messages", json={"message": "hi"})

        reset = client.post(f"/sessions/{session_id}/reset")
        history = client.get(f"/sessions/{session_id}/messages").json()

        self.assertEqual(reset.status_code, 204)
        self.assertEqual([m["type"] for m in history], ["system"])

    def test_history_survives_new_manager(self) -> None:
        first_client = self._client()
        session_id = self._new_session(first_client)
        first_client.post(f"/sessions/{session_id}/messages", json={"message": "first"})

        # 新 store / manager 实例读同一个 SQLite 文件。
        second_client = self._client()
        history = second_client.get(f"/sessions/{session_id}/messages").json()

        self.assertIn("echo:first", [m["content"] for m in history])

    def test_unknown_session_returns_fresh_context(self) -> None:
        client = self._client()
        history = client.get("/sessions/never-used/messages").json()
        self.assertEqual([m["type"] for m in history], ["system"])

    def test_empty_message_is_rejected(self) -> None:
        client = self._client()
        session_id = self._new_session(client)
        response = client.post(f"/sessions/{session_id}/messages", json={"message": ""})
        self.assertEqual(response.status_code, 422)

    def test_max_steps_error_maps_to_400(self) -> None:
        client = self._client(LoopingModel(), max_step=2)
        session_id = self._new_session(client)

        response = client.post(
            f"/sessions/{session_id}/messages", json={"message": "loop"}
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("最大步数", response.json()["detail"])

    def test_stream_endpoint_pushes_incremental_text(self) -> None:
        client = self._client(StreamingEchoModel())
        session_id = self._new_session(client)

        response = client.post(
            f"/sessions/{session_id}/messages/stream", json={"message": "hi"}
        )

        self.assertEqual(response.status_code, 200)
        events = _parse_sse(response.text)
        self.assertEqual([e["type"] for e in events], ["text", "text", "done"])
        self.assertEqual(
            "".join(e["text"] for e in events if e["type"] == "text"),
            "echo:hi",
        )

        history = client.get(f"/sessions/{session_id}/messages").json()
        self.assertIn("echo:hi", [m["content"] for m in history])

    def test_stream_endpoint_reports_error_event(self) -> None:
        client = self._client(LoopingModel(), max_step=2)
        session_id = self._new_session(client)

        response = client.post(
            f"/sessions/{session_id}/messages/stream", json={"message": "loop"}
        )

        self.assertEqual(response.status_code, 200)
        events = _parse_sse(response.text)
        self.assertEqual(events[-1]["type"], "error")
        self.assertIn("最大步数", events[-1]["detail"])


if __name__ == "__main__":
    unittest.main()
