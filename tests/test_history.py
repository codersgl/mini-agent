import tempfile
import unittest
from pathlib import Path

from mini_agent import (
    Agent,
    AgentConfig,
    AssistantMessage,
    Context,
    HistoryStore,
    InMemoryHistoryStore,
    SqliteHistoryStore,
    SystemMessage,
    ToolRequest,
    ToolResponse,
    UserMessage,
)
from mini_agent.tools import default_registry


class FakeModel:
    def __init__(self, *responses: AssistantMessage) -> None:
        self.responses = list(responses)

    def __call__(self, messages):
        return self.responses.pop(0)


class SerializationTest(unittest.TestCase):
    def test_round_trips_each_message_type(self) -> None:
        messages: list[Context] = [
            SystemMessage(content="sys"),
            UserMessage(content="hello"),
            AssistantMessage(
                content="",
                tool_calls=[
                    ToolRequest(id="call_1", tool_name="echo", params={"text": "hi"})
                ],
            ),
            ToolResponse(content="hi", tool_call_id="call_1"),
        ]

        restored = [Context.from_dict(message.to_dict()) for message in messages]

        self.assertEqual(restored, messages)

    def test_assistant_without_tool_calls_round_trips(self) -> None:
        message = AssistantMessage(content="done")

        self.assertEqual(Context.from_dict(message.to_dict()), message)

    def test_unknown_type_raises(self) -> None:
        with self.assertRaises(ValueError):
            Context.from_dict({"type": "nope", "content": ""})


class InMemoryHistoryStoreTest(unittest.TestCase):
    def test_missing_session_returns_empty(self) -> None:
        self.assertEqual(InMemoryHistoryStore().load("none"), [])

    def test_load_returns_a_copy(self) -> None:
        store = InMemoryHistoryStore()
        store.save("s1", [UserMessage(content="hello")])

        loaded = store.load("s1")
        loaded.append(UserMessage(content="extra"))

        self.assertEqual(len(store.load("s1")), 1)

    def test_implements_history_store_protocol(self) -> None:
        self.assertIsInstance(InMemoryHistoryStore(), HistoryStore)


class SqliteHistoryStoreTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = SqliteHistoryStore(self.root / "history.db")

    def test_missing_session_returns_empty(self) -> None:
        self.assertEqual(self.store.load("none"), [])

    def test_round_trips_all_message_types(self) -> None:
        history: list[Context] = [
            SystemMessage(content="sys"),
            UserMessage(content="hello"),
            AssistantMessage(
                content="",
                tool_calls=[
                    ToolRequest(id="call_1", tool_name="echo", params={"text": "hi"})
                ],
            ),
            ToolResponse(content="hi", tool_call_id="call_1"),
        ]

        self.store.save("s1", history)

        self.assertEqual(self.store.load("s1"), history)

    def test_save_overwrites_previous_history(self) -> None:
        self.store.save("s1", [UserMessage(content="one")])
        self.store.save("s1", [UserMessage(content="two")])

        self.assertEqual(self.store.load("s1"), [UserMessage(content="two")])

    def test_sessions_are_isolated(self) -> None:
        self.store.save("a", [UserMessage(content="a")])
        self.store.save("b", [UserMessage(content="b")])

        self.assertEqual(self.store.load("a"), [UserMessage(content="a")])
        self.assertEqual(self.store.load("b"), [UserMessage(content="b")])

    def test_persists_across_instances(self) -> None:
        self.store.save("s1", [UserMessage(content="hi")])

        reopened = SqliteHistoryStore(self.root / "history.db")

        self.assertEqual(reopened.load("s1"), [UserMessage(content="hi")])

    def test_creates_parent_directories(self) -> None:
        path = self.root / "nested" / "dir" / "history.db"

        SqliteHistoryStore(path)

        self.assertTrue(path.exists())

    def test_implements_history_store_protocol(self) -> None:
        self.assertIsInstance(self.store, HistoryStore)


class AgentHistoryRestoreTest(unittest.TestCase):
    def _agent(self, history: list[Context] | None = None) -> Agent:
        return Agent(
            model=FakeModel(AssistantMessage(content="ok")),
            tools=default_registry(),
            config=AgentConfig(max_step=2, system_prompt="current"),
            history=history,
        )

    def test_replaces_stored_system_prompt_with_current_one(self) -> None:
        previous: list[Context] = [
            SystemMessage(content="old"),
            UserMessage(content="hi"),
            AssistantMessage(content="hello"),
        ]

        agent = self._agent(previous)

        self.assertEqual(agent.history[0], SystemMessage(content="current"))
        self.assertEqual(len(agent.history), 3)
        self.assertEqual(agent.history[1].content, "hi")
        self.assertEqual(agent.history[2].content, "hello")

    def test_empty_history_keeps_only_system_prompt(self) -> None:
        self.assertEqual(
            self._agent([]).history, [SystemMessage(content="current")]
        )

    def test_store_round_trip_through_serialization(self) -> None:
        store = InMemoryHistoryStore()
        first = self._agent()
        first.run("hello")
        store.save("s1", first.history)

        restored = [
            Context.from_dict(message.to_dict()) for message in store.load("s1")
        ]

        self.assertEqual(self._agent(restored).history, first.history)


if __name__ == "__main__":
    unittest.main()
