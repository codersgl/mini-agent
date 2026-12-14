"""存储端口拆分后的契约测试：两份实现都要满足每个窄端口。"""

from __future__ import annotations

from pathlib import Path

from mini_agent import (
    HistoryStore,
    InMemoryHistoryStore,
    SessionMetaStore,
    SessionStore,
    SqliteHistoryStore,
    TaskQueue,
    TurnQueue,
    UserMessage,
    VersionedHistoryStore,
    WorkspaceStore,
)


def _stores(tmp_path: Path) -> list[object]:
    return [InMemoryHistoryStore(), SqliteHistoryStore(tmp_path / "store.db")]


def test_both_implementations_satisfy_every_narrow_protocol(tmp_path: Path) -> None:
    protocols = (
        HistoryStore,
        SessionMetaStore,
        WorkspaceStore,
        TaskQueue,
        TurnQueue,
        VersionedHistoryStore,
        SessionStore,
    )
    for store in _stores(tmp_path):
        for protocol in protocols:
            assert isinstance(store, protocol), protocol


def test_narrow_ports_do_not_mix_unrelated_methods() -> None:
    """HistoryStore 回到最小端口：不该再带 workspace / 任务队列方法。"""
    assert set(HistoryStore.__protocol_attrs__) == {"load", "save"}  # type: ignore[attr-defined]


def test_history_and_metadata_contract(tmp_path: Path) -> None:
    for store in _stores(tmp_path):
        store.save("s1", [UserMessage(content="hi")])
        assert store.load("s1") == [UserMessage(content="hi")]
        assert store.exists("s1") is True

        store.set_title("s1", "标题")
        assert store.get_title("s1") == "标题"
        assert any(item.session_id == "s1" for item in store.list_sessions())

        store.delete("s1")
        assert store.exists("s1") is False
        assert store.load("s1") == []


def test_workspace_contract(tmp_path: Path) -> None:
    for store in _stores(tmp_path):
        workspace = store.create_workspace("w1", "工作区", str(tmp_path))
        assert store.get_workspace(workspace.id) is not None
        assert [item.id for item in store.list_workspaces()] == [workspace.id]

        store.rename_workspace(workspace.id, "改名")
        assert store.get_workspace(workspace.id).name == "改名"  # type: ignore[union-attr]

        store.set_session_workspace("s1", workspace.id)
        assert store.get_session_workspace("s1") == workspace.id

        assert store.delete_workspace(workspace.id) == ["s1"]
        assert store.get_workspace(workspace.id) is None


def test_task_queue_contract(tmp_path: Path) -> None:
    for store in _stores(tmp_path):
        store.create_background_task(
            task_id="t1",
            session_id="s1",
            tool_call_id="c1",
            command="echo hi",
            cwd=str(tmp_path),
            timeout=30,
        )
        task = store.get_background_task("t1")
        assert task is not None and task["status"] == "queued"
        assert task["task_kind"] == "notify"

        claimed = store.claim_background_task("w1", lease_seconds=30)
        assert claimed is not None and claimed["task_id"] == "t1"

        store.finish_background_task("t1", status="succeeded", exit_code=0)
        assert store.get_background_task("t1")["status"] == "succeeded"  # type: ignore[index]


def test_task_kind_records_resume(tmp_path: Path) -> None:
    for store in _stores(tmp_path):
        store.create_background_task(
            task_id="r1",
            session_id="s1",
            tool_call_id="c1",
            command="echo hi",
            kind="resume",
        )
        assert store.get_background_task("r1")["task_kind"] == "resume"  # type: ignore[index]


def test_turn_queue_contract(tmp_path: Path) -> None:
    """TurnQueue 的 per-session mailbox 契约：两份实现都要满足。"""
    for store in _stores(tmp_path):
        store.save("s1", [])
        base = store.get_revision("s1")
        turn_id = store.enqueue_session_turn("s1", "user", {"message": "hi"})
        turn = store.get_session_turn(turn_id)
        assert turn is not None
        assert turn["state"] == "queued" and turn["kind"] == "user"
        assert [t["turn_id"] for t in store.list_session_turns("s1")] == [turn_id]
        assert store.list_session_turn_sessions() == ["s1"]
        assert store.get_session_turn_head("s1")["turn_id"] == turn_id  # type: ignore[index]
        assert store.get_session_state("s1")["phase"] == "idle"

        assert store.claim_session_turn(turn_id, "w1") is True
        assert store.claim_session_turn(turn_id, "w1") is False
        assert store.get_session_turn(turn_id)["attempts"] == 1  # type: ignore[index]

        assert (
            store.commit_session_turn(
                "s1",
                turn_id,
                [UserMessage(content="x")],
                expected_revision=base,
                phase="idle",
            )
            is True
        )
        assert store.get_session_turn(turn_id)["state"] == "done"  # type: ignore[index]
        assert store.load("s1")[-1].content == "x"
        assert store.delete_session_turns("s1") == 1
        assert store.list_session_turns("s1") == []


def test_versioned_history_cas_contract(tmp_path: Path) -> None:
    for store in _stores(tmp_path):
        store.save("s1", [UserMessage(content="one")])
        revision = store.get_revision("s1")
        assert revision >= 1

        new_revision = store.save_if_revision(
            "s1", [UserMessage(content="two")], revision
        )
        assert new_revision == revision + 1
        assert store.load("s1") == [UserMessage(content="two")]
        assert store.get_revision("s1") == new_revision

        # 旧 revision 再写：CAS 失败，不覆盖别人的改动。
        assert (
            store.save_if_revision("s1", [UserMessage(content="stale")], revision)
            is None
        )
        assert store.load("s1") == [UserMessage(content="two")]
