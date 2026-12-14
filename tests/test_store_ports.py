"""存储端口拆分后的契约测试：两份实现都要满足每个窄端口。"""

from __future__ import annotations

from pathlib import Path

from mini_agent import (
    ContinuationStore,
    HistoryStore,
    InMemoryHistoryStore,
    PendingMessageStore,
    SessionMetaStore,
    SessionStore,
    SqliteHistoryStore,
    TaskQueue,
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
        ContinuationStore,
        PendingMessageStore,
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


def test_task_queue_and_continuation_contract(tmp_path: Path) -> None:
    for store in _stores(tmp_path):
        store.create_background_task(
            task_id="t1",
            session_id="s1",
            tool_call_id="c1",
            command="echo hi",
            cwd=str(tmp_path),
            timeout=30,
        )
        assert store.get_background_task("t1")["status"] == "queued"  # type: ignore[index]
        assert store.has_pending_continuation("s1") is True

        claimed = store.claim_background_task("w1", lease_seconds=30)
        assert claimed is not None and claimed["task_id"] == "t1"

        store.finish_background_task("t1", status="succeeded", exit_code=0)
        ready = store.list_ready_continuations()
        assert [item["task_id"] for item in ready] == ["t1"]
        assert store.claim_task_continuation("t1") is True
        store.set_task_continuation_state("t1", "continued")
        assert store.has_pending_continuation("s1") is False


def test_pending_message_queue_contract(tmp_path: Path) -> None:
    attachments = [{"media_type": "image/png", "data": "AAAA"}]
    for store in _stores(tmp_path):
        assert store.count_pending_messages("s1") == 0
        assert store.enqueue_pending_message("s1", "first") == 1
        assert store.enqueue_pending_message("s1", "second", attachments) == 2
        rows = store.list_pending_messages("s1")
        assert [row["message"] for row in rows] == ["first", "second"]
        assert rows[1]["attachments"] == attachments

        claimed = store.claim_pending_message("s1")
        assert claimed is not None and claimed["message"] == "first"
        store.restore_pending_message(claimed)
        assert store.count_pending_messages("s1") == 2
        assert store.claim_pending_message("s1")["message"] == "first"  # type: ignore[index]

        assert store.delete_pending_messages("s1") == 1
        assert store.count_pending_messages("s1") == 0
        assert store.claim_pending_message("s1") is None


def test_has_suspended_turn_only_counts_resume_continuations(tmp_path: Path) -> None:
    for store in _stores(tmp_path):
        store.create_background_task(
            task_id="n1", session_id="s1", tool_call_id="c1", command="echo 1"
        )
        store.create_background_task(
            task_id="r1",
            session_id="s2",
            tool_call_id="c2",
            command="echo 2",
            kind="resume",
        )
        assert store.has_suspended_turn("s1") is False  # notify 不算挂起型回合
        assert store.has_suspended_turn("s2") is True
        assert store.has_pending_continuation("s1") is True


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
