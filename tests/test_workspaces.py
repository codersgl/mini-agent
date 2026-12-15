"""工作区（会话分组 + 工具根目录）相关测试。"""

from __future__ import annotations

from pathlib import Path

import pytest

from mini_agent import (
    Agent,
    AgentConfig,
    InMemoryHistoryStore,
    Workspace,
)
from mini_agent.storage import SqliteHistoryStore
from mini_agent.tools import ToolRegistry, default_registry

TestClient = pytest.importorskip(
    "fastapi.testclient", reason="需要安装 web extra: uv sync --extra web"
).TestClient

from mini_agent.interfaces.web import (  # noqa: E402 - 需先 importorskip
    SecurityConfig,
    SessionManager,
    create_app,
)

TEST_TOKEN = "test-token"


class EchoModel:
    def __call__(self, messages):
        from mini_agent import AssistantMessage

        last = next(m for m in reversed(messages) if m.type == "user")
        return AssistantMessage(content=f"echo:{last.content}")


def _factory(model=None):
    def build(**kwargs):
        return Agent(
            model=model or EchoModel(),
            tools=ToolRegistry(),
            config=AgentConfig(system_prompt="test", context_window=1000),
            history=kwargs.get("history"),
        )

    return build


@pytest.fixture
def client(tmp_path: Path):
    manager = SessionManager(
        store=SqliteHistoryStore(tmp_path / "sessions.db"),
        factory=_factory(),
        default_workspace_root=tmp_path,
    )
    c = TestClient(
        create_app(manager, static_dir=None, security=SecurityConfig(token=TEST_TOKEN))
    )
    c.headers["Authorization"] = f"Bearer {TEST_TOKEN}"
    return c


def test_default_workspace_is_seeded(client, tmp_path: Path) -> None:
    workspaces = client.get("/workspaces").json()
    assert len(workspaces) == 1
    assert workspaces[0]["name"] == tmp_path.name


def test_create_workspace_and_assign_session(client, tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()

    created = client.post("/workspaces", json={"name": "项目", "root": str(proj)})
    assert created.status_code == 201
    workspace_id = created.json()["id"]
    assert created.json()["root"] == str(proj)

    session = client.post(f"/sessions?workspace_id={workspace_id}").json()
    assert session["workspace_id"] == workspace_id

    listing = client.get("/sessions").json()
    entry = next(it for it in listing if it["session_id"] == session["session_id"])
    assert entry["workspace_id"] == workspace_id


def test_new_session_without_workspace_uses_default(client) -> None:
    default_id = client.get("/workspaces").json()[0]["id"]
    session = client.post("/sessions").json()
    assert session["workspace_id"] == default_id


def test_create_workspace_rejects_missing_dir(client, tmp_path: Path) -> None:
    response = client.post(
        "/workspaces", json={"name": "x", "root": str(tmp_path / "nope")}
    )
    assert response.status_code == 400


def test_create_workspace_rejects_file(client, tmp_path: Path) -> None:
    file_path = tmp_path / "a.txt"
    file_path.write_text("hi", encoding="utf-8")
    response = client.post("/workspaces", json={"name": "x", "root": str(file_path)})
    assert response.status_code == 400


def test_session_with_unknown_workspace_is_404(client) -> None:
    response = client.post("/sessions?workspace_id=deadbeef")
    assert response.status_code == 404


def test_delete_workspace_cascades_sessions(client, tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    workspace_id = client.post(
        "/workspaces", json={"name": "项目", "root": str(proj)}
    ).json()["id"]
    session_id = client.post(f"/sessions?workspace_id={workspace_id}").json()[
        "session_id"
    ]

    deleted = client.delete(f"/workspaces/{workspace_id}")
    assert deleted.status_code == 204

    ids = {it["session_id"] for it in client.get("/sessions").json()}
    assert session_id not in ids
    assert client.delete("/workspaces/deadbeef").status_code == 404


def test_rename_workspace(client) -> None:
    workspace = client.get("/workspaces").json()[0]
    response = client.patch(f"/workspaces/{workspace['id']}", json={"name": "新名字"})
    assert response.status_code == 200
    assert response.json()["name"] == "新名字"
    assert client.patch("/workspaces/nope", json={"name": "x"}).status_code == 404


def test_bootstrap_migrates_orphan_sessions(tmp_path: Path) -> None:
    db = tmp_path / "sessions.db"
    store = SqliteHistoryStore(db)
    # 模拟旧库：一个没有任何 workspace_id 的会话。
    store.save("legacy", [])

    manager = SessionManager(
        store=store, factory=_factory(), default_workspace_root=tmp_path
    )
    default_id = manager.bootstrap_workspaces()

    assert store.get_session_workspace("legacy") == default_id


def test_default_registry_applies_root(tmp_path: Path) -> None:
    (tmp_path / "inside.txt").write_text("hello", encoding="utf-8")
    registry = default_registry(root=tmp_path)

    read_file = registry.get("read_file")
    assert read_file is not None
    assert read_file({"path": "inside.txt"}) == "hello"

    with pytest.raises(ValueError):
        read_file({"path": "../escape.txt"})


def test_in_memory_store_workspaces_round_trip() -> None:
    store = InMemoryHistoryStore()
    workspace = store.create_workspace("w1", "项目", "/tmp/proj")
    assert isinstance(workspace, Workspace)
    assert store.get_workspace("w1") == workspace
    assert [item.id for item in store.list_workspaces()] == ["w1"]

    store.save("s1", [])
    store.set_session_workspace("s1", "w1")
    assert store.get_session_workspace("s1") == "w1"
    assert store.list_sessions()[0].workspace_id == "w1"

    removed = store.delete_workspace("w1")
    assert removed == ["s1"]
    assert store.get_workspace("w1") is None


def test_default_workspace_named_after_directory(client, tmp_path: Path) -> None:
    workspaces = client.get("/workspaces").json()
    assert workspaces[0]["name"] == tmp_path.name


def test_bootstrap_renames_legacy_default_workspace(tmp_path: Path) -> None:
    store = SqliteHistoryStore(tmp_path / "sessions.db")
    store.create_workspace("w1", "默认工作区", str(tmp_path))

    manager = SessionManager(
        store=store, factory=_factory(), default_workspace_root=tmp_path
    )
    manager.bootstrap_workspaces()

    renamed = store.get_workspace("w1")
    assert renamed is not None
    assert renamed.name == tmp_path.name


def test_bootstrap_renames_default_by_own_root_not_cwd(tmp_path: Path) -> None:
    """即使服务器从别的目录启动，也按工作区自身根目录名重命名。"""
    store = SqliteHistoryStore(tmp_path / "sessions.db")
    project = tmp_path / "mini-agent"
    project.mkdir()
    store.create_workspace("w1", "默认工作区", str(project))

    manager = SessionManager(
        store=store,
        factory=_factory(),
        default_workspace_root=tmp_path / "somewhere-else",
    )
    manager.bootstrap_workspaces()

    renamed = store.get_workspace("w1")
    assert renamed is not None
    assert renamed.name == "mini-agent"


def _prompt_settings():
    from mini_agent import AgentConfig, ModelConfig, ProviderConfig, Settings

    return Settings(
        model=ModelConfig(
            model_name="m", provider=ProviderConfig(name="p", api_key="k")
        ),
        agent=AgentConfig(system_prompt="base", context_window=1000),
        context_window_explicit=True,
    )


def test_workspace_agents_md_loaded_when_trusted(tmp_path: Path) -> None:
    from mini_agent.bootstrap import build_agent
    from mini_agent.core.trust import set_trust

    project = tmp_path / "proj"
    project.mkdir()
    (project / "AGENTS.md").write_text("项目规则", encoding="utf-8")
    set_trust(project.resolve(), True)

    agent = build_agent(_prompt_settings(), workspace_root=project)

    assert agent.history[0].content == "base\n\n项目规则"


def test_workspace_agents_md_skipped_when_untrusted(tmp_path: Path) -> None:
    from mini_agent.bootstrap import build_agent

    project = tmp_path / "proj2"
    project.mkdir()
    (project / "AGENTS.md").write_text("秘密", encoding="utf-8")

    agent = build_agent(_prompt_settings(), workspace_root=project)

    assert agent.history[0].content == "base"


# ---------------------------------------------------------------------------
# 目录浏览（新建工作区可视化选择）
# ---------------------------------------------------------------------------


def test_browse_directories_lists_subdirs(client, tmp_path: Path) -> None:
    (tmp_path / "alpha").mkdir()
    (tmp_path / "beta").mkdir()
    (tmp_path / "note.txt").write_text("x", encoding="utf-8")

    data = client.get("/fs/directories", params={"path": str(tmp_path)}).json()
    assert data["path"] == str(tmp_path.resolve())
    # 只列目录，不列文件；按名称排序。
    assert [entry["name"] for entry in data["entries"]] == ["alpha", "beta"]
    assert data["truncated"] is False


def test_browse_without_path_uses_default_root(client, tmp_path: Path) -> None:
    (tmp_path / "proj").mkdir()
    data = client.get("/fs/directories").json()
    assert data["path"] == str(tmp_path.resolve())
    assert [entry["name"] for entry in data["entries"]] == ["proj"]
    # 至少提供默认根目录作为快捷位置。
    assert any(root["path"] == str(tmp_path.resolve()) for root in data["roots"])


def test_browse_rejects_missing_directory(client, tmp_path: Path) -> None:
    response = client.get("/fs/directories", params={"path": str(tmp_path / "nope")})
    assert response.status_code == 400


def test_browse_requires_token(tmp_path: Path) -> None:
    manager = SessionManager(
        store=SqliteHistoryStore(tmp_path / "sessions.db"),
        factory=_factory(),
        default_workspace_root=tmp_path,
    )
    c = TestClient(
        create_app(manager, static_dir=None, security=SecurityConfig(token=TEST_TOKEN))
    )
    # 未带 token：受保护的 /fs 应拒绝。
    assert c.get("/fs/directories").status_code == 401


def test_browse_respects_allowed_roots(tmp_path: Path) -> None:
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    (allowed / "inside").mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()

    manager = SessionManager(
        store=SqliteHistoryStore(tmp_path / "sessions.db"),
        factory=_factory(),
        default_workspace_root=tmp_path,
        allowed_workspace_roots=[allowed],
    )
    c = TestClient(
        create_app(manager, static_dir=None, security=SecurityConfig(token=TEST_TOKEN))
    )
    c.headers["Authorization"] = f"Bearer {TEST_TOKEN}"

    inside = c.get("/fs/directories", params={"path": str(allowed)}).json()
    assert inside["path"] == str(allowed.resolve())
    # 位于白名单根目录：不能继续向上。
    assert inside["parent"] is None
    assert [entry["name"] for entry in inside["entries"]] == ["inside"]

    # 白名单之外的目录被拒绝。
    assert c.get("/fs/directories", params={"path": str(outside)}).status_code == 400


# ---------------------------------------------------------------------------
# @ 文件提及：工作区文件搜索
# ---------------------------------------------------------------------------


def test_search_session_files_by_query(client, tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("x", encoding="utf-8")
    (tmp_path / "README.md").write_text("x", encoding="utf-8")
    session_id = client.post("/sessions").json()["session_id"]

    data = client.get(f"/sessions/{session_id}/files", params={"q": "app"}).json()
    assert [entry["path"] for entry in data["entries"]] == ["src/app.py"]
    assert data["entries"][0]["name"] == "app.py"
    assert data["truncated"] is False


def test_search_session_files_empty_query_lists_files(client, tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("x", encoding="utf-8")
    (tmp_path / "README.md").write_text("x", encoding="utf-8")
    session_id = client.post("/sessions").json()["session_id"]

    data = client.get(f"/sessions/{session_id}/files").json()
    assert {"README.md", "src/app.py"} <= {entry["path"] for entry in data["entries"]}


def test_search_session_files_is_scoped_to_workspace(client, tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "only.txt").write_text("x", encoding="utf-8")
    (tmp_path / "outside.txt").write_text("x", encoding="utf-8")
    workspace_id = client.post(
        "/workspaces", json={"name": "项目", "root": str(proj)}
    ).json()["id"]
    session_id = client.post(f"/sessions?workspace_id={workspace_id}").json()[
        "session_id"
    ]

    data = client.get(f"/sessions/{session_id}/files").json()
    assert [entry["path"] for entry in data["entries"]] == ["only.txt"]


def test_search_session_files_skips_noise_dirs(client, tmp_path: Path) -> None:
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "lib.js").write_text("x", encoding="utf-8")
    (tmp_path / "keep.py").write_text("x", encoding="utf-8")
    session_id = client.post("/sessions").json()["session_id"]

    data = client.get(f"/sessions/{session_id}/files", params={"q": "lib"}).json()
    assert data["entries"] == []


def test_search_session_files_ranks_and_truncates(client, tmp_path: Path) -> None:
    (tmp_path / "agent.py").write_text("x", encoding="utf-8")
    (tmp_path / "my_agent_notes.md").write_text("x", encoding="utf-8")
    (tmp_path / "agent").mkdir()
    (tmp_path / "agent" / "loop.py").write_text("x", encoding="utf-8")
    session_id = client.post("/sessions").json()["session_id"]

    data = client.get(f"/sessions/{session_id}/files", params={"q": "agent"}).json()
    paths = [entry["path"] for entry in data["entries"]]
    assert paths[0] == "agent.py"
    assert "agent/loop.py" in paths

    limited = client.get(
        f"/sessions/{session_id}/files", params={"q": "agent", "limit": 1}
    ).json()
    assert len(limited["entries"]) == 1
    assert limited["truncated"] is True


def test_search_session_files_requires_token(tmp_path: Path) -> None:
    manager = SessionManager(
        store=SqliteHistoryStore(tmp_path / "sessions.db"),
        factory=_factory(),
        default_workspace_root=tmp_path,
    )
    c = TestClient(
        create_app(manager, static_dir=None, security=SecurityConfig(token=TEST_TOKEN))
    )
    assert c.get("/sessions/whatever/files").status_code == 401
