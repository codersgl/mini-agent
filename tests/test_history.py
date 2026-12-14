from pathlib import Path

import pytest

from mini_agent import (
    Agent,
    AgentConfig,
    AssistantMessage,
    Context,
    HistoryStore,
    ImageAttachment,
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


def test_user_message_with_images_round_trips() -> None:
    message = UserMessage(
        content="看图",
        attachments=[
            ImageAttachment(media_type="image/png", data="AAAA"),
            ImageAttachment(media_type="image/jpeg", data="BBBB"),
        ],
    )

    data = message.to_dict()
    assert [a["media_type"] for a in data["attachments"]] == [
        "image/png",
        "image/jpeg",
    ]
    assert Context.from_dict(data) == message


def test_user_message_without_images_omits_attachments() -> None:
    data = UserMessage(content="hi").to_dict()

    assert "attachments" not in data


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
    SqliteHistoryStore(tmp_path / "history.db").save("s1", [UserMessage(content="hi")])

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

    restored = [Context.from_dict(message.to_dict()) for message in store.load("s1")]

    assert _agent(restored).history == first.history


def test_title_defaults_to_none(store: SqliteHistoryStore) -> None:
    assert store.get_title("none") is None


def test_exists_reflects_saved_sessions_and_titles(
    store: SqliteHistoryStore,
) -> None:
    assert store.exists("nope") is False

    store.save("a", [UserMessage(content="hi")])
    assert store.exists("a") is True

    # 仅标题（尚无消息）也算存在。
    store.set_title("b", "仅标题")
    assert store.exists("b") is True


def test_set_and_get_title_survives_message_save(store: SqliteHistoryStore) -> None:
    store.save("s1", [UserMessage(content="hi")])
    store.set_title("s1", "项目结构概览")

    assert store.get_title("s1") == "项目结构概览"

    # 覆盖写历史不应清掉标题。
    store.save("s1", [UserMessage(content="again")])
    assert store.get_title("s1") == "项目结构概览"


def test_set_title_on_unknown_session_keeps_empty_history(
    store: SqliteHistoryStore,
) -> None:
    store.set_title("s2", "仅标题")

    assert store.get_title("s2") == "仅标题"
    assert store.load("s2") == []


def test_clear_title(store: SqliteHistoryStore) -> None:
    store.set_title("s3", "临时标题")
    store.set_title("s3", None)

    assert store.get_title("s3") is None


def test_list_sessions_includes_titles(store: SqliteHistoryStore) -> None:
    store.save("a", [UserMessage(content="a")])
    store.set_title("a", "会话 A")
    store.save("b", [UserMessage(content="b")])
    store.set_title("b", "会话 B")

    sessions = store.list_sessions()
    titles = {item.session_id: item.title for item in sessions}

    assert titles == {"a": "会话 A", "b": "会话 B"}


def test_migrates_legacy_db_without_title_column(tmp_path: Path) -> None:
    import sqlite3

    path = tmp_path / "legacy.db"
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE session_history ("
        "session_id TEXT PRIMARY KEY, "
        "messages TEXT NOT NULL, "
        "updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
    )
    conn.execute(
        "INSERT INTO session_history (session_id, messages) VALUES ('s1', '[]')"
    )
    conn.commit()
    conn.close()

    store = SqliteHistoryStore(path)
    store.set_title("s1", "旧库标题")

    assert store.get_title("s1") == "旧库标题"
    assert store.load("s1") == []


def test_migrates_legacy_session_turns_without_base_revision(tmp_path: Path) -> None:
    import sqlite3

    path = tmp_path / "legacy_turns.db"
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE session_turns ("
        "turn_id TEXT PRIMARY KEY, "
        "session_id TEXT NOT NULL, "
        "seq INTEGER NOT NULL, "
        "kind TEXT NOT NULL, "
        "payload TEXT NOT NULL DEFAULT '{}', "
        "state TEXT NOT NULL DEFAULT 'queued', "
        "attempts INTEGER NOT NULL DEFAULT 0, "
        "available_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, "
        "lease_owner TEXT, "
        "lease_until TEXT, "
        "last_error TEXT, "
        "created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, "
        "updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, "
        "UNIQUE (session_id, seq))"
    )
    conn.commit()
    conn.close()

    store = SqliteHistoryStore(path)
    store.save("s1", [])
    turn_id = store.enqueue_session_turn("s1", "user", {"message": "hi"})

    assert store.get_session_turn(turn_id)["base_revision"] == 0
    assert store.claim_session_turn(turn_id, "worker-1") is True
    assert store.get_session_turn(turn_id)["base_revision"] == 1


def test_in_memory_store_supports_titles() -> None:
    store = InMemoryHistoryStore()
    store.set_title("s1", "标题")

    assert store.get_title("s1") == "标题"
    assert [item.session_id for item in store.list_sessions()] == ["s1"]


def test_delete_removes_session(store: SqliteHistoryStore) -> None:
    store.save("s1", [UserMessage(content="hi")])
    store.set_title("s1", "标题")

    store.delete("s1")

    assert store.load("s1") == []
    assert store.get_title("s1") is None
    assert store.exists("s1") is False
    assert store.list_sessions() == []


def test_in_memory_store_delete() -> None:
    store = InMemoryHistoryStore()
    store.save("s1", [UserMessage(content="hi")])
    store.set_title("s1", "标题")

    store.delete("s1")

    assert store.exists("s1") is False
    assert store.list_sessions() == []
