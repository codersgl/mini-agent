from pathlib import Path

import pytest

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


def _history() -> list[Context]:
    return [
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


@pytest.fixture
def store(tmp_path: Path) -> SqliteHistoryStore:
    return SqliteHistoryStore(tmp_path / "history.db")


def _agent(history: list[Context] | None = None) -> Agent:
    return Agent(
        model=FakeModel(AssistantMessage(content="ok")),
        tools=default_registry(),
        config=AgentConfig(system_prompt="current"),
        history=history,
    )


def test_round_trips_each_message_type() -> None:
    messages = _history()

    restored = [Context.from_dict(message.to_dict()) for message in messages]

    assert restored == messages


def test_assistant_without_tool_calls_round_trips() -> None:
    message = AssistantMessage(content="done")

    assert Context.from_dict(message.to_dict()) == message


def test_assistant_reasoning_content_round_trips() -> None:
    message = AssistantMessage(content="done", reasoning_content="because")

    data = message.to_dict()

    assert data["reasoning_content"] == "because"
    assert Context.from_dict(data) == message


def test_empty_reasoning_content_is_omitted() -> None:
    data = AssistantMessage(content="done").to_dict()

    assert "reasoning_content" not in data


def test_unknown_type_raises() -> None:
    with pytest.raises(ValueError):
        Context.from_dict({"type": "nope", "content": ""})


def test_missing_session_returns_empty() -> None:
    assert InMemoryHistoryStore().load("none") == []


def test_load_returns_a_copy() -> None:
    store = InMemoryHistoryStore()
    store.save("s1", [UserMessage(content="hello")])

    loaded = store.load("s1")
    loaded.append(UserMessage(content="extra"))

    assert len(store.load("s1")) == 1


def test_in_memory_store_implements_history_store_protocol() -> None:
    assert isinstance(InMemoryHistoryStore(), HistoryStore)


def test_sqlite_missing_session_returns_empty(store: SqliteHistoryStore) -> None:
    assert store.load("none") == []


def test_sqlite_round_trips_all_message_types(store: SqliteHistoryStore) -> None:
    history = _history()

    store.save("s1", history)

    assert store.load("s1") == history


def test_save_overwrites_previous_history(store: SqliteHistoryStore) -> None:
    store.save("s1", [UserMessage(content="one")])
    store.save("s1", [UserMessage(content="two")])

    assert store.load("s1") == [UserMessage(content="two")]


def test_sessions_are_isolated(store: SqliteHistoryStore) -> None:
    store.save("a", [UserMessage(content="a")])
    store.save("b", [UserMessage(content="b")])

    assert store.load("a") == [UserMessage(content="a")]
    assert store.load("b") == [UserMessage(content="b")]


def test_persists_across_instances(tmp_path: Path) -> None:
    SqliteHistoryStore(tmp_path / "history.db").save(
        "s1", [UserMessage(content="hi")]
    )

    reopened = SqliteHistoryStore(tmp_path / "history.db")

    assert reopened.load("s1") == [UserMessage(content="hi")]


def test_creates_parent_directories(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "dir" / "history.db"

    SqliteHistoryStore(path)

    assert path.exists()


def test_sqlite_store_implements_history_store_protocol(
    store: SqliteHistoryStore,
) -> None:
    assert isinstance(store, HistoryStore)


def test_replaces_stored_system_prompt_with_current_one() -> None:
    previous: list[Context] = [
        SystemMessage(content="old"),
        UserMessage(content="hi"),
        AssistantMessage(content="hello"),
    ]

    agent = _agent(previous)

    assert agent.history[0] == SystemMessage(content="current")
    assert len(agent.history) == 3
    assert agent.history[1].content == "hi"
    assert agent.history[2].content == "hello"


def test_empty_history_keeps_only_system_prompt() -> None:
    assert _agent([]).history == [SystemMessage(content="current")]


def test_store_round_trip_through_serialization() -> None:
    store = InMemoryHistoryStore()
    first = _agent()
    first.run("hello")
    store.save("s1", first.history)

    restored = [
        Context.from_dict(message.to_dict()) for message in store.load("s1")
    ]

    assert _agent(restored).history == first.history
