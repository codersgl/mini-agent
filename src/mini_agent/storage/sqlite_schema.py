"""SQLite 适配器的 schema、行映射与字段常量（内部共享）。"""

from __future__ import annotations

import json
from typing import Any

_TASK_FIELDS = (
    "task_id",
    "session_id",
    "tool_call_id",
    "command",
    "cwd",
    "timeout",
    "status",
    "attempt",
    "worker_id",
    "lease_until",
    "exit_code",
    "output_path",
    "output_preview",
    "created_at",
    "updated_at",
)
_TASK_SELECT = ", ".join(_TASK_FIELDS)


def _task_row(row: tuple[Any, ...]) -> dict[str, Any]:
    return dict(zip(_TASK_FIELDS, row, strict=True))


_TURN_FIELDS = (
    "turn_id",
    "session_id",
    "seq",
    "kind",
    "payload",
    "state",
    "attempts",
    "base_revision",
    "available_at",
    "lease_owner",
    "lease_until",
    "last_error",
    "created_at",
    "updated_at",
)
_TURN_SELECT = ", ".join(_TURN_FIELDS)


def _turn_row(row: tuple[Any, ...]) -> dict[str, Any]:
    data = dict(zip(_TURN_FIELDS, row, strict=True))
    try:
        data["payload"] = json.loads(data.get("payload") or "{}")
    except ValueError:
        data["payload"] = {}
    return data


_SCHEMA = """
CREATE TABLE IF NOT EXISTS session_history (
    session_id TEXT PRIMARY KEY,
    messages TEXT NOT NULL,
    title TEXT,
    workspace_id TEXT,
    revision INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS workspaces (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    root TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS background_tasks (
    task_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    tool_call_id TEXT NOT NULL,
    command TEXT NOT NULL,
    cwd TEXT NOT NULL DEFAULT '',
    timeout REAL,
    status TEXT NOT NULL DEFAULT 'queued',
    attempt INTEGER NOT NULL DEFAULT 0,
    worker_id TEXT,
    lease_until TEXT,
    exit_code INTEGER,
    output_path TEXT,
    output_preview TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS task_continuations (
    task_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    tool_call_id TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending',
    kind TEXT NOT NULL DEFAULT 'notify',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS pending_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    message TEXT NOT NULL,
    attachments TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS session_turns (
    turn_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    kind TEXT NOT NULL,
    payload TEXT NOT NULL DEFAULT '{}',
    state TEXT NOT NULL DEFAULT 'queued',
    attempts INTEGER NOT NULL DEFAULT 0,
    base_revision INTEGER NOT NULL DEFAULT 0,
    available_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    lease_owner TEXT,
    lease_until TEXT,
    last_error TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (session_id, seq)
);
CREATE TABLE IF NOT EXISTS session_state (
    session_id TEXT PRIMARY KEY,
    phase TEXT NOT NULL DEFAULT 'idle',
    active_turn_id TEXT,
    awaiting_tool_call_id TEXT,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE UNIQUE INDEX IF NOT EXISTS session_turns_one_running
    ON session_turns(session_id) WHERE state = 'running'
"""


