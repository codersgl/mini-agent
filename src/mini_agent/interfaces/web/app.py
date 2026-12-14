"""FastAPI 适配层：HTTP 请求 → SessionManager → Agent。"""

from __future__ import annotations

import contextlib
import json
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from ...core.config import load_settings, normalize_reasoning_effort
from ...core.errors import ConfigError, MiniAgentError
from ...storage import SqliteHistoryStore
from .security import SecurityConfig, SecurityMiddleware
from .sessions import SessionManager


class _NoCacheStaticFiles(StaticFiles):
    """静态资源带 ``Cache-Control: no-cache``。

    本地控制台经常在没有构建步骤的情况下热改前端，默认的启发式缓存会让浏览器
    继续用旧 ``index.html`` / ``*.js``，导致改动“看不到”。``no-cache`` 要求
    浏览器每次带条件请求重新校验（命中时返回 304，开销极小），从而总能拿到最新
    资源；它不影响真正的缓存复用，只是强制校验。
    """

    def file_response(self, *args: Any, **kwargs: Any):  # type: ignore[override]
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


class ChatRequest(BaseModel):
    # 单条消息上限，避免超大输入撑爆内存 / 上下文。
    message: str = Field(min_length=1, max_length=100_000)


class SessionInfo(BaseModel):
    session_id: str
    title: str | None = None


class SessionSummaryInfo(BaseModel):
    session_id: str
    title: str | None = None
    updated_at: str | None = None


class TitleInfo(BaseModel):
    session_id: str
    title: str | None = None


class TitleUpdate(BaseModel):
    title: str


class ContextInfo(BaseModel):
    tokens: int
    limit: int
    percent: float


class SettingsInfo(BaseModel):
    reasoning_effort: str | None
    context_window: int


class SettingsUpdate(BaseModel):
    reasoning_effort: str | None = None


class ChatResponse(BaseModel):
    content: str
    messages: list[dict[str, Any]]
    usage: ContextInfo
    title: str | None = None


class CompactResponse(BaseModel):
    compacted: bool
    summarized_turns: int
    kept_turns: int
    before: ContextInfo
    after: ContextInfo
    messages: list[dict[str, Any]]


class _AutoStatic:
    """哨兵：表示「未显式指定 ``static_dir``，自动定位内置前端目录」。"""


_AUTO_STATIC = _AutoStatic()


def default_static_dir() -> Path | None:
    """定位内置前端目录。

    优先级：
    1. 随 wheel 打包、位于本模块旁的 ``static/``（``pip install`` 后的情况）；
    2. 开发仓库根目录的 ``web/``（源码检出 / editable 安装）；
    3. 当前工作目录下的 ``web/``（兼容旧行为）。

    都找不到时返回 ``None``：此时只提供 API，不挂载前端。
    """
    module_dir = Path(__file__).resolve().parent
    candidates = [module_dir / "static"]
    # 开发布局：.../src/mini_agent/interfaces/web/app.py -> <repo>/web
    with contextlib.suppress(IndexError):
        candidates.append(module_dir.parents[3] / "web")
    candidates.append(Path.cwd() / "web")
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    return None


def create_app(
    manager: SessionManager | None = None,
    *,
    db_path: str | Path = "sessions.db",
    static_dir: str | Path | _AutoStatic | None = _AUTO_STATIC,
    security: SecurityConfig | None = None,
) -> FastAPI:
    """构建应用；``manager`` 可由测试注入（配合假模型，避免真实请求）。

    ``static_dir`` 省略时自动定位内置前端（见 :func:`default_static_dir`）；
    显式传入 ``None`` 可关闭静态挂载（仅 API）。

    ``security`` 省略时按默认策略生成一次性 token 并强制鉴权；实例挂在
    ``app.state.security`` 上，便于取得 ``token``（例如打印带 token 的访问地址）。
    """
    app = FastAPI(title="mini-agent", version="0.1.0")
    if manager is None:
        manager = SessionManager(
            store=SqliteHistoryStore(db_path),
            settings=load_settings(),
        )
    app.state.sessions = manager
    if security is None:
        security = SecurityConfig()
    app.state.security = security

    @app.post("/sessions", response_model=SessionInfo, status_code=201)
    def create_session(replaces: str | None = None) -> SessionInfo:
        # 会话按需创建：首次访问（发消息、改设置或查用量）时才恢复历史并构造 Agent。
        # 但同时立刻落盘一个空会话，保证它从创建起就出现在会话列表里，切换后不会“消失”。
        session_id = uuid.uuid4().hex
        manager.create(session_id)
        # 可选：新建时顺手清理上一个空会话（没有非 system 消息才会被删）。
        if replaces and replaces != session_id:
            manager.discard_if_empty(replaces)
        return SessionInfo(session_id=session_id)

    @app.get("/sessions", response_model=list[SessionSummaryInfo])
    def list_sessions() -> list[SessionSummaryInfo]:
        return [
            SessionSummaryInfo(
                session_id=item.session_id,
                title=item.title,
                updated_at=item.updated_at,
            )
            for item in manager.list_sessions()
        ]

    @app.get("/sessions/{session_id}", response_model=SessionInfo)
    def get_session(session_id: str) -> SessionInfo:
        return SessionInfo(session_id=session_id, title=manager.get_title(session_id))

    @app.put("/sessions/{session_id}/title", response_model=TitleInfo)
    def set_session_title(session_id: str, body: TitleUpdate) -> TitleInfo:
        title = body.title.strip()
        if not title:
            raise HTTPException(status_code=400, detail="标题不能为空")
        if not manager.has_session(session_id):
            raise HTTPException(status_code=404, detail="会话不存在")
        manager.set_title(session_id, title)
        return TitleInfo(session_id=session_id, title=title)

    @app.post("/sessions/{session_id}/title", response_model=TitleInfo)
    def regenerate_session_title(session_id: str) -> TitleInfo:
        session = manager.get(session_id)
        with session.lock:
            title = manager.regenerate_title(session_id, session.agent)
        if title is None:
            raise HTTPException(
                status_code=400,
                detail="无法生成标题：会话可能还没有用户消息",
            )
        return TitleInfo(session_id=session_id, title=title)

    @app.post("/sessions/{session_id}/messages", response_model=ChatResponse)
    def send_message(session_id: str, body: ChatRequest) -> ChatResponse:
        session = manager.get(session_id)
        with session.lock:
            try:
                reply = session.agent.run(body.message)
            except MiniAgentError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            manager.save(session_id, session.agent)
            title = manager.ensure_title(session_id, session.agent)
            messages = [message.to_dict() for message in session.agent.history]
            usage = session.agent.context_usage()
        return ChatResponse(
            content=reply.content,
            messages=messages,
            usage=ContextInfo(**usage.to_dict()),
            title=title,
        )

    @app.get("/sessions/{session_id}/messages")
    def get_history(session_id: str) -> list[dict[str, Any]]:
        session = manager.get(session_id)
        return [message.to_dict() for message in session.agent.history]

    @app.get("/sessions/{session_id}/context", response_model=ContextInfo)
    def get_context(session_id: str) -> ContextInfo:
        session = manager.get(session_id)
        with session.lock:
            usage = session.agent.context_usage()
        return ContextInfo(**usage.to_dict())

    @app.get("/sessions/{session_id}/settings", response_model=SettingsInfo)
    def get_session_settings(session_id: str) -> SettingsInfo:
        session = manager.get(session_id)
        with session.lock:
            return SettingsInfo(
                reasoning_effort=session.agent.reasoning_effort,
                context_window=session.agent.context_window,
            )

    @app.patch("/sessions/{session_id}/settings", response_model=SettingsInfo)
    def update_session_settings(
        session_id: str, body: SettingsUpdate
    ) -> SettingsInfo:
        session = manager.get(session_id)
        effort = None
        provided = "reasoning_effort" in body.model_fields_set
        if provided:
            try:
                effort = normalize_reasoning_effort(body.reasoning_effort)
            except ConfigError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

        with session.lock:
            if provided:
                session.agent.set_reasoning_effort(effort)
            return SettingsInfo(
                reasoning_effort=session.agent.reasoning_effort,
                context_window=session.agent.context_window,
            )

    @app.post("/sessions/{session_id}/compact", response_model=CompactResponse)
    def compact_session(session_id: str) -> CompactResponse:
        session = manager.get(session_id)
        with session.lock:
            try:
                result = session.agent.compact()
            except MiniAgentError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            manager.save(session_id, session.agent)
            messages = [message.to_dict() for message in session.agent.history]
        return CompactResponse(
            compacted=result.compacted,
            summarized_turns=result.summarized_turns,
            kept_turns=result.kept_turns,
            before=ContextInfo(**result.before.to_dict()),
            after=ContextInfo(**result.after.to_dict()),
            messages=messages,
        )

    @app.post("/sessions/{session_id}/messages/stream")
    def stream_message(session_id: str, body: ChatRequest) -> StreamingResponse:
        """SSE：逐条推送 ``text`` / ``tool_call`` / ``tool_result`` / ``done``，
        回合结束后追加一个 ``title`` 事件（会话标题）。"""
        session = manager.get(session_id)

        def events() -> Iterator[str]:
            with session.lock:
                stream = session.agent.run_stream(body.message)
                try:
                    for event in stream:
                        yield _sse(event.to_dict())
                    # 回合正常结束后再生成标题，用独立事件下发，
                    # 避免标题生成的耗时拖慢 done 事件。
                    title = manager.ensure_title(session_id, session.agent)
                    if title:
                        yield _sse({"type": "title", "title": title})
                except MiniAgentError as exc:
                    yield _sse({"type": "error", "detail": str(exc)})
                finally:
                    # 客户端中止（停止按钮）时关闭流：核心层会补齐中断的
                    # 工具结果，历史仍可复用；随后落盘已产生的部分。
                    stream.close()
                    manager.save(session_id, session.agent)

        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/sessions/{session_id}/reset", status_code=204)
    def reset_session(session_id: str) -> None:
        manager.reset(session_id)

    @app.delete("/sessions/{session_id}", status_code=204)
    def delete_session(session_id: str) -> None:
        if not manager.delete(session_id):
            raise HTTPException(status_code=404, detail="会话不存在")

    if static_dir is _AUTO_STATIC:
        directory = default_static_dir()
    elif static_dir is not None:
        directory = Path(static_dir)
    else:
        directory = None
    if directory is not None and directory.is_dir():
        app.mount(
            "/",
            _NoCacheStaticFiles(directory=directory, html=True),
            name="web",
        )

    app.add_middleware(SecurityMiddleware, config=security)
    return app


def _sse(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
