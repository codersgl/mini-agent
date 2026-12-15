"""FastAPI 适配层：HTTP 请求 → SessionManager → Agent。

路由以模块级 :data:`router` 声明、处理函数平铺为顶层函数，便于单独控制复杂度；
处理函数通过 ``request.app.state.sessions`` 取得当前 :class:`SessionManager`。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import threading
import uuid
from collections.abc import AsyncIterator, Iterator
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _pkg_version
from pathlib import Path
from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles

from ...core.cancel import Cancelled, CancelToken
from ...core.config import load_settings, normalize_reasoning_effort
from ...core.errors import ConfigError, MiniAgentError
from ...core.events import RunFinished, TaskSuspended
from ...core.history import Workspace
from ...core.messages import ImageAttachment
from ...storage import SqliteHistoryStore
from .schemas import (
    ChatRequest,
    ChatResponse,
    CompactResponse,
    ContextInfo,
    DirectoryEntryInfo,
    DirectoryListingInfo,
    FileEntryInfo,
    FileSearchInfo,
    ProviderInfo,
    RegenerateRequest,
    SessionInfo,
    SessionSummaryInfo,
    SettingsInfo,
    SettingsUpdate,
    TitleInfo,
    TitleUpdate,
    WorkspaceCreate,
    WorkspaceInfo,
    WorkspaceUpdate,
    _parse_attachments,
)
from .security import SecurityConfig, SecurityMiddleware
from .sessions import Session, SessionManager

logger = logging.getLogger(__name__)

# 版本号唯一来源是 pyproject.toml；这里读取已安装分发的元数据，避免硬编码漂移。
try:
    _APP_VERSION = _pkg_version("mini-agent-toolkit")
except PackageNotFoundError:  # 源码直接运行且未安装时的兜底
    _APP_VERSION = "0.0.0+unknown"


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


router = APIRouter()


def _manager(request: Request) -> SessionManager:
    return request.app.state.sessions


def _messages(session: Session) -> list[dict[str, Any]]:
    return [message.to_dict() for message in session.agent.history]


def _queued_sse(queue_position: int) -> Iterator[str]:
    """挂起期间把消息排队的 SSE 回执（该请求不开始新回合）。"""
    yield _sse({"type": "queued", "queue_position": queue_position})


def _enqueue_while_suspended(
    manager: SessionManager,
    session_id: str,
    message: str,
    attachments: list[ImageAttachment],
) -> int:
    """挂起型回合尚未续跑时：把新消息排队，等续跑完成后自动送出。

    不能直接把它 append 成 UserMessage：挂起时最后一个 assistant 消息的
    tool_call 还没有 ToolResponse，历史会变成 assistant(tool_calls) → user，
    provider 会以 400 拒绝整个请求（SSE 断开，前端只看到“网络错误”）。
    """
    return manager.queue_message(session_id, message, attachments)


def _available_provider_infos(manager: SessionManager) -> list[ProviderInfo]:
    """当前配置里可切换的 provider 列表（只暴露非敏感字段）。"""
    settings = manager.settings
    providers = settings.available_providers.values() if settings else []
    return [
        ProviderInfo(
            name=provider.name,
            base_url=provider.base_url,
            has_key=bool(provider.api_key),
        )
        for provider in sorted(providers, key=lambda item: item.name)
    ]


def _settings_info(session: Session, manager: SessionManager) -> SettingsInfo:
    agent = session.agent
    return SettingsInfo(
        reasoning_effort=agent.reasoning_effort,
        context_window=agent.context_window,
        model=agent.model_name,
        provider=agent.provider_name,
        available_providers=_available_provider_infos(manager),
    )


@router.post("/sessions", response_model=SessionInfo, status_code=201)
def create_session(
    request: Request,
    replaces: str | None = None,
    workspace_id: str | None = None,
) -> SessionInfo:
    # 会话按需创建：首次访问（发消息、改设置或查用量）时才恢复历史并构造 Agent。
    # 但同时立刻落盘一个空会话，保证它从创建起就出现在会话列表里，切换后不会“消失”。
    manager = _manager(request)
    if workspace_id is not None and manager.get_workspace(workspace_id) is None:
        raise HTTPException(status_code=404, detail="工作区不存在")
    session_id = uuid.uuid4().hex
    manager.create(session_id, workspace_id=workspace_id)
    # 可选：新建时顺手清理上一个空会话（没有非 system 消息才会被删）。
    if replaces and replaces != session_id:
        manager.discard_if_empty(replaces)
    return SessionInfo(
        session_id=session_id,
        workspace_id=manager.get_session_workspace(session_id),
    )


def _workspace_info(workspace: Workspace) -> WorkspaceInfo:
    return WorkspaceInfo(
        id=workspace.id,
        name=workspace.name,
        root=workspace.root,
        created_at=workspace.created_at,
        updated_at=workspace.updated_at,
    )


@router.get("/workspaces", response_model=list[WorkspaceInfo])
def list_workspaces(request: Request) -> list[WorkspaceInfo]:
    return [_workspace_info(item) for item in _manager(request).list_workspaces()]


@router.post("/workspaces", response_model=WorkspaceInfo, status_code=201)
def create_workspace(body: WorkspaceCreate, request: Request) -> WorkspaceInfo:
    manager = _manager(request)
    try:
        workspace = manager.create_workspace(body.name, body.root)
    except ConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _workspace_info(workspace)


@router.delete("/workspaces/{workspace_id}", status_code=204)
def delete_workspace(workspace_id: str, request: Request) -> None:
    if not _manager(request).delete_workspace(workspace_id):
        raise HTTPException(status_code=404, detail="工作区不存在")


@router.patch("/workspaces/{workspace_id}", response_model=WorkspaceInfo)
def rename_workspace(
    workspace_id: str, body: WorkspaceUpdate, request: Request
) -> WorkspaceInfo:
    manager = _manager(request)
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="工作区名称不能为空")
    if not manager.rename_workspace(workspace_id, name):
        raise HTTPException(status_code=404, detail="工作区不存在")
    workspace = manager.get_workspace(workspace_id)
    if workspace is None:
        raise HTTPException(status_code=404, detail="工作区不存在")
    return _workspace_info(workspace)


@router.get("/fs/directories", response_model=DirectoryListingInfo)
def browse_directories(
    request: Request, path: str | None = None
) -> DirectoryListingInfo:
    """列出目录下的子目录，供前端「新建工作区」可视化选择（免手输绝对路径）。"""
    try:
        listing = _manager(request).browse_directories(path)
    except ConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return DirectoryListingInfo(
        path=listing.path,
        parent=listing.parent,
        entries=[
            DirectoryEntryInfo(name=entry.name, path=entry.path)
            for entry in listing.entries
        ],
        roots=[
            DirectoryEntryInfo(name=root.name, path=root.path) for root in listing.roots
        ],
        truncated=listing.truncated,
    )


@router.get("/sessions/{session_id}/files", response_model=FileSearchInfo)
def search_session_files(
    session_id: str,
    request: Request,
    q: str = Query(default="", max_length=200),
    limit: int = Query(default=50, ge=1, le=200),
) -> FileSearchInfo:
    """按路径片段搜索会话工作区里的文件，供输入框 `@` 文件提及使用。"""
    result = _manager(request).search_files(session_id, query=q, limit=limit)
    return FileSearchInfo(
        entries=[
            FileEntryInfo(path=entry.path, name=entry.name) for entry in result.entries
        ],
        truncated=result.truncated,
    )


@router.get("/sessions", response_model=list[SessionSummaryInfo])
def list_sessions(request: Request) -> list[SessionSummaryInfo]:
    return [
        SessionSummaryInfo(
            session_id=item.session_id,
            title=item.title,
            updated_at=item.updated_at,
            workspace_id=item.workspace_id,
        )
        for item in _manager(request).list_sessions()
    ]


@router.get("/sessions/{session_id}", response_model=SessionInfo)
def get_session(session_id: str, request: Request) -> SessionInfo:
    manager = _manager(request)
    return SessionInfo(
        session_id=session_id,
        title=manager.get_title(session_id),
        workspace_id=manager.get_session_workspace(session_id),
    )


@router.put("/sessions/{session_id}/title", response_model=TitleInfo)
def set_session_title(
    session_id: str, body: TitleUpdate, request: Request
) -> TitleInfo:
    title = body.title.strip()
    if not title:
        raise HTTPException(status_code=400, detail="标题不能为空")
    manager = _manager(request)
    if not manager.has_session(session_id):
        raise HTTPException(status_code=404, detail="会话不存在")
    manager.set_title(session_id, title)
    return TitleInfo(session_id=session_id, title=title)


@router.post("/sessions/{session_id}/title", response_model=TitleInfo)
def regenerate_session_title(session_id: str, request: Request) -> TitleInfo:
    manager = _manager(request)
    with manager.locked(session_id) as session:
        title = manager.regenerate_title(session_id, session.agent)
    if title is None:
        raise HTTPException(
            status_code=400,
            detail="无法生成标题：会话可能还没有用户消息",
        )
    return TitleInfo(session_id=session_id, title=title)


@router.post("/sessions/{session_id}/messages", response_model=ChatResponse)
def send_message(session_id: str, body: ChatRequest, request: Request) -> ChatResponse:
    manager = _manager(request)
    attachments = _parse_attachments(body.images)
    with manager.locked(session_id) as session:
        if manager.has_suspended_turn(session_id):
            position = _enqueue_while_suspended(
                manager, session_id, body.message, attachments
            )
            return ChatResponse(
                content="",
                messages=_messages(session),
                usage=ContextInfo(**session.agent.context_usage().to_dict()),
                queued=True,
                queue_position=position,
            )
        suspended_task: TaskSuspended | None = None
        reply = None
        try:
            for event in session.agent.run_stream(
                body.message, attachments=attachments
            ):
                if isinstance(event, TaskSuspended):
                    suspended_task = event
                    break
                if isinstance(event, RunFinished):
                    reply = event.message
        except MiniAgentError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if suspended_task is not None:
            # 非流式路径同样要落显式状态：拦截下一条消息靠 session_state.phase。
            manager.store.set_session_state(
                session_id,
                "suspended",
                awaiting_tool_call_id=suspended_task.tool_call_id,
            )
        manager.save(session_id, session.agent)
        messages = _messages(session)
        usage = session.agent.context_usage()
        first_user_text = session.agent.first_user_text()
    if suspended_task is not None:
        # 回合已挂起：等后台任务完成后由续跑线程接着做，这里先回执。
        return ChatResponse(
            content="",
            messages=messages,
            usage=ContextInfo(**usage.to_dict()),
            suspended=True,
            task_id=suspended_task.task_id,
        )
    # 标题与会话解耦：仅凭首条用户消息、用独立的无工具模型生成并落盘。
    # 放到锁外，避免标题的模型往返占用会话锁。非流式接口契约需要同步返回标题。
    title = manager.ensure_title_isolated(session_id, first_user_text)
    return ChatResponse(
        content=reply.content if reply is not None else "",
        messages=messages,
        usage=ContextInfo(**usage.to_dict()),
        title=title,
    )


def _rewind_for_regenerate(
    session: Session, body: RegenerateRequest | None
) -> tuple[str, list[ImageAttachment]] | None:
    """回退到最后一条用户消息，返回本轮要用的文本与图片。

    ``body.message`` 为 None 时原样重跑原用户消息；给了 `message` 则改写该条
    用户消息后重发（编辑后重发）。没有用户消息可回退时返回 None。
    """
    last_user = session.agent.rewind_to_last_user_message()
    if last_user is None:
        return None
    if body is not None and body.message is not None:
        message = body.message
        if not message.strip() and not body.images:
            raise HTTPException(status_code=400, detail="消息内容不能为空")
        attachments = (
            _parse_attachments(body.images)
            if body.images is not None
            else list(last_user.attachments or [])
        )
    else:
        message = last_user.content
        attachments = list(last_user.attachments or [])
    return message, attachments


def _run_agent_turn(
    session: Session, message: str, attachments: list[ImageAttachment] | None
) -> tuple[Any, TaskSuspended | None]:
    """非流式跑一轮：返回（最终 assistant 消息, 挂起任务事件）。"""
    for event in session.agent.run_stream(message, attachments=attachments):
        if isinstance(event, TaskSuspended):
            return None, event
        if isinstance(event, RunFinished):
            return event.message, None
    return None, None


@router.post("/sessions/{session_id}/regenerate", response_model=ChatResponse)
def regenerate_message(
    session_id: str, request: Request, body: RegenerateRequest | None = None
) -> ChatResponse:
    """重新生成最后一条回答；带 ``message`` 时先改写最后一条用户消息（编辑后重发）。"""
    manager = _manager(request)
    if manager.has_pending_continuation(session_id):
        raise HTTPException(
            status_code=400, detail="会话有进行中的后台任务，暂时无法重新生成"
        )
    with manager.locked(session_id) as session:
        snapshot = list(session.agent.history)
        try:
            inputs = _rewind_for_regenerate(session, body)
        except HTTPException:
            session.agent.restore_history(snapshot)
            raise
        if inputs is None:
            raise HTTPException(status_code=400, detail="没有可重新生成的用户消息")
        message, attachments = inputs
        try:
            reply, suspended_task = _run_agent_turn(session, message, attachments)
        except MiniAgentError as exc:
            session.agent.restore_history(snapshot)
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception:
            session.agent.restore_history(snapshot)
            raise
        if suspended_task is not None:
            manager.store.set_session_state(
                session_id,
                "suspended",
                awaiting_tool_call_id=suspended_task.tool_call_id,
            )
        manager.save(session_id, session.agent)
        messages = _messages(session)
        usage = session.agent.context_usage()
        first_user_text = session.agent.first_user_text()
    if suspended_task is not None:
        return ChatResponse(
            content="",
            messages=messages,
            usage=ContextInfo(**usage.to_dict()),
            suspended=True,
            task_id=suspended_task.task_id,
        )
    title = manager.ensure_title_isolated(session_id, first_user_text)
    return ChatResponse(
        content=reply.content if reply is not None else "",
        messages=messages,
        usage=ContextInfo(**usage.to_dict()),
        title=title,
    )


@router.post("/sessions/{session_id}/regenerate/stream")
def stream_regenerate(
    session_id: str, request: Request, body: RegenerateRequest | None = None
) -> StreamingResponse:
    """「重新生成」/「编辑后重发」的 SSE 版本，事件流与 ``messages/stream`` 相同。"""
    manager = _manager(request)
    if manager.has_pending_continuation(session_id):
        raise HTTPException(
            status_code=400, detail="会话有进行中的后台任务，暂时无法重新生成"
        )
    edit_message: str | None = None
    edit_images: list[ImageAttachment] | None = None
    if body is not None and body.message is not None:
        edit_message = body.message
        if not edit_message.strip() and not body.images:
            raise HTTPException(status_code=400, detail="消息内容不能为空")
        if body.images is not None:
            edit_images = _parse_attachments(body.images)
    session = manager.get(session_id)
    return StreamingResponse(
        _stream_sse(
            session_id,
            session,
            manager,
            "",
            rewind=True,
            edit_message=edit_message,
            edit_images=edit_images,
        ),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/sessions/{session_id}/messages")
def get_history(session_id: str, request: Request) -> list[dict[str, Any]]:
    session = _manager(request).get(session_id)
    # 读取不加会话锁：``agent.history`` 返回的是列表快照，生成期间也能立即返回，
    # 不会被整整一轮生成阻塞。写入仍由 ``session.lock`` 串行化，读到的是一致快照。
    return _messages(session)


@router.get("/sessions/{session_id}/context", response_model=ContextInfo)
def get_context(session_id: str, request: Request) -> ContextInfo:
    session = _manager(request).get(session_id)
    # 同上：context_usage 基于历史快照估算，无需占用会话锁，避免生成期间被阻塞。
    usage = session.agent.context_usage()
    return ContextInfo(**usage.to_dict())


@router.get("/sessions/{session_id}/settings", response_model=SettingsInfo)
def get_session_settings(session_id: str, request: Request) -> SettingsInfo:
    manager = _manager(request)
    session = manager.get(session_id)
    # 只读取不可变/近不可变的展示字段，不需要阻塞在生成锁上。
    return _settings_info(session, manager)


@router.patch("/sessions/{session_id}/settings", response_model=SettingsInfo)
def update_session_settings(
    session_id: str, body: SettingsUpdate, request: Request
) -> SettingsInfo:
    fields = body.model_fields_set
    effort_provided = "reasoning_effort" in fields
    model_provided = "model" in fields or "provider" in fields

    effort = None
    if effort_provided:
        try:
            effort = normalize_reasoning_effort(body.reasoning_effort)
        except ConfigError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    manager = _manager(request)
    with manager.locked(session_id) as session:
        if model_provided:
            _apply_model_change(session_id, body, manager, session)
        if effort_provided:
            session.agent.set_reasoning_effort(effort)
        return _settings_info(session, manager)


def _apply_model_change(
    session_id: str,
    body: SettingsUpdate,
    manager: SessionManager,
    session: Session,
) -> None:
    """处理 PATCH 里的 provider / model 字段：校验后切换到新模型（原地替换）。"""
    settings = manager.settings
    # 未显式提供的字段回退到当前值，再回退到配置默认值。
    provider_name = body.provider if "provider" in body.model_fields_set else None
    model_name = body.model if "model" in body.model_fields_set else None
    if not provider_name:
        provider_name = session.agent.provider_name or (
            settings.model.provider.name if settings else ""
        )
    if not model_name:
        model_name = session.agent.model_name or (
            settings.model.model_name if settings else ""
        )
    provider_name = provider_name.strip()
    model_name = model_name.strip()
    if not provider_name:
        raise HTTPException(status_code=400, detail="缺少 provider")
    if not model_name:
        raise HTTPException(status_code=400, detail="缺少模型名称")

    try:
        manager.change_model(session_id, provider_name, model_name)
    except ConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/sessions/{session_id}/compact", response_model=CompactResponse)
def compact_session(session_id: str, request: Request) -> CompactResponse:
    manager = _manager(request)
    with manager.locked(session_id) as session:
        try:
            result = session.agent.compact()
        except MiniAgentError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        manager.save(session_id, session.agent)
        messages = _messages(session)
    return CompactResponse(
        compacted=result.compacted,
        summarized_turns=result.summarized_turns,
        kept_turns=result.kept_turns,
        before=ContextInfo(**result.before.to_dict()),
        after=ContextInfo(**result.after.to_dict()),
        messages=messages,
    )


_SSE_DONE = object()


def _prepare_stream_inputs(
    session: Session,
    message: str,
    attachments: list[ImageAttachment] | None,
    *,
    rewind: bool,
    edit_message: str | None,
    edit_images: list[ImageAttachment] | None,
) -> tuple[str, list[ImageAttachment] | None, list | None]:
    """处理重生成路径的输入：回退最后一条用户消息并取回对应的文本 / 图片。"""
    if not rewind:
        return message, attachments, None
    snapshot = list(session.agent.history)
    last_user = session.agent.rewind_to_last_user_message()
    if last_user is None:
        raise MiniAgentError("没有可重新生成的用户消息")
    if edit_message is not None:
        return (
            edit_message,
            edit_images
            if edit_images is not None
            else list(last_user.attachments or []),
            snapshot,
        )
    return last_user.content, list(last_user.attachments or []), snapshot


def _sse_events(
    session_id: str,
    session: Session,
    manager: SessionManager,
    message: str,
    attachments: list[ImageAttachment] | None = None,
    cancel: CancelToken | None = None,
    *,
    rewind: bool = False,
    edit_message: str | None = None,
    edit_images: list[ImageAttachment] | None = None,
) -> Iterator[str]:
    title_pending = False
    first_user_text: str | None = None
    snapshot: list | None = None
    try:
        # 生成（会持续改 history）用会话锁串行化，防止同会话并发写互相交错。
        with manager.locked(session_id):
            message, attachments, snapshot = _prepare_stream_inputs(
                session,
                message,
                attachments,
                rewind=rewind,
                edit_message=edit_message,
                edit_images=edit_images,
            )
            stream = session.agent.run_stream(
                message, attachments=attachments, cancel=cancel
            )
            try:
                for event in stream:
                    payload = event.to_dict()
                    if payload.get("type") == "done":
                        # 仅“首个回合且尚无标题”才需要生成标题。把这个判断随 done
                        # 下发给前端（title_pending），前端据此按需轮询标题，
                        # 避免每一轮都无谓轮询。
                        first_user_text = session.agent.first_user_text()
                        pending = bool(first_user_text) and not manager.get_title(
                            session_id
                        )
                        title_pending = pending
                        payload["title_pending"] = pending
                    if payload.get("type") == "task_suspended":
                        manager.store.set_session_state(
                            session_id,
                            "suspended",
                            awaiting_tool_call_id=payload.get("tool_call_id"),
                        )
                    yield _sse(payload)
                    # 客户端已断开时尽快收尾，释放会话锁并落盘已产生的部分。
                    if cancel is not None and cancel.is_cancelled():
                        return
            finally:
                # 客户端中止（停止按钮）时关闭流：核心层会补齐中断的工具结果，
                # 历史仍可复用；随后落盘已产生的部分。
                stream.close()
                manager.save(session_id, session.agent)
        # 走到这里流即结束（done 之后立即关闭，**不再等待标题**）。标题改由后台线程
        # 生成：与会话解耦、不占用本次请求/会话锁，前端按 title_pending 轮询取回。
        if title_pending and first_user_text:
            manager.schedule_title(session_id, first_user_text)
    except MiniAgentError as exc:
        if snapshot is not None:
            session.agent.restore_history(snapshot)
            manager.save(session_id, session.agent)
        yield _sse({"type": "error", "detail": str(exc)})
    except Exception as exc:  # 流已开始，只能用 error 事件报告
        if snapshot is not None:
            session.agent.restore_history(snapshot)
            manager.save(session_id, session.agent)
        logger.exception("SSE 生成过程中出现未预期错误")
        yield _sse({"type": "error", "detail": f"{type(exc).__name__}: {exc}"})


def _call_sse_events(
    session_id: str,
    session: Session,
    manager: SessionManager,
    message: str,
    attachments: list[ImageAttachment] | None,
    cancel: CancelToken | None,
    rewind: bool,
    edit_message: str | None,
    edit_images: list[ImageAttachment] | None,
) -> Iterator[str]:
    """调用 ``_sse_events``：普通的直接调用保持原签名（兼容 monkeypatch）。"""
    if rewind:
        return _sse_events(
            session_id,
            session,
            manager,
            message,
            attachments,
            cancel=cancel,
            rewind=True,
            edit_message=edit_message,
            edit_images=edit_images,
        )
    return _sse_events(
        session_id, session, manager, message, attachments, cancel=cancel
    )


async def _stream_sse(
    session_id: str,
    session: Session,
    manager: SessionManager,
    message: str,
    attachments: list[ImageAttachment] | None = None,
    *,
    rewind: bool = False,
    edit_message: str | None = None,
    edit_images: list[ImageAttachment] | None = None,
) -> AsyncIterator[str]:
    """把同步的 SSE 生成器桥接成异步生成器，并保证客户端断开时被正确关闭。

    Starlette 会把同步生成器交给 ``iterate_in_threadpool``，但它在客户端断开时
    **不会关闭**被包裹的同步迭代器：于是一个阻塞在工具/模型调用里的任务会一直
    跑下去，而它持有的 ``session.lock`` 直到垃圾回收才释放（可能永不发生），导致
    该会话后续任何请求（重进会话、再发消息）都永久卡在“思考中”。

    这里改为：在后台线程里驱动 ``_sse_events``（该线程独占生成器、锁与落盘），
    通过 ``asyncio.Queue`` 把事件交给异步端。异步端被取消（断开）时在 ``finally``
    里置位 ``stop``，后台线程在下一个事件边界退出并执行 ``_sse_events`` 的
    ``finally``（关闭流 + 落盘 + 释放锁），从而不会泄漏会话锁。
    """
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[object] = asyncio.Queue()
    cancel = CancelToken()

    def push(item: object) -> None:
        # 事件循环已关闭（进程退出）时忽略无法投递的事件。
        with contextlib.suppress(RuntimeError):
            loop.call_soon_threadsafe(queue.put_nowait, item)

    def worker() -> None:
        try:
            for chunk in _call_sse_events(
                session_id,
                session,
                manager,
                message,
                attachments,
                cancel,
                rewind,
                edit_message,
                edit_images,
            ):
                if cancel.is_cancelled():
                    break
                push(chunk)
        except Cancelled:
            pass
        except BaseException as exc:  # noqa: BLE001 - 透传给消费端再抛出
            push(exc)
        finally:
            push(_SSE_DONE)

    threading.Thread(
        target=worker, name=f"mini-agent-sse-{session_id[:8]}", daemon=True
    ).start()
    try:
        while True:
            item = await queue.get()
            if item is _SSE_DONE:
                return
            if isinstance(item, BaseException):
                raise item
            yield item  # type: ignore[misc]
    finally:
        # 断开（停止按钮）时：置位取消令牌，触发模型流关闭 / 子进程终止，
        # 让后台线程立刻退出并执行 _sse_events 的 finally（落盘 + 释放会话锁）。
        cancel.cancel()


@router.post("/sessions/{session_id}/messages/stream")
def stream_message(
    session_id: str, body: ChatRequest, request: Request
) -> StreamingResponse:
    """SSE：逐条推送 ``text`` / ``tool_call`` / ``tool_result`` / ``done``，
    回合结束后追加一个 ``title`` 事件（会话标题）。"""
    manager = _manager(request)
    session = manager.get(session_id)
    attachments = _parse_attachments(body.images)
    if manager.has_suspended_turn(session_id):
        position = _enqueue_while_suspended(
            manager, session_id, body.message, attachments
        )
        return StreamingResponse(
            _queued_sse(position),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )
    return StreamingResponse(
        _stream_sse(session_id, session, manager, body.message, attachments),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _task_public(task: dict[str, Any]) -> dict[str, Any]:
    """后台任务对外的公开字段（不含 cwd 等内部细节）。"""
    keys = (
        "task_id",
        "session_id",
        "tool_call_id",
        "command",
        "status",
        "attempt",
        "exit_code",
        "output_path",
        "output_preview",
        "created_at",
        "updated_at",
    )
    return {key: task.get(key) for key in keys}


@router.get("/sessions/{session_id}/tasks")
def list_session_tasks(session_id: str, request: Request) -> list[dict[str, Any]]:
    return [
        _task_public(task)
        for task in _manager(request).store.list_background_tasks(session_id)
    ]


@router.get("/sessions/{session_id}/status")
def get_session_status(session_id: str, request: Request) -> dict[str, Any]:
    """前端轮询用：该会话是否有挂起的后台任务回合（及排队消息数）。"""
    manager = _manager(request)
    return {
        "pending_continuation": manager.has_pending_continuation(session_id),
        "queued_messages": manager.queued_message_count(session_id),
    }


@router.get("/tasks/{task_id}")
def get_task(task_id: str, request: Request) -> dict[str, Any]:
    task = _manager(request).store.get_background_task(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return _task_public(task)


@router.post("/tasks/{task_id}/cancel")
def cancel_task(task_id: str, request: Request) -> dict[str, Any]:
    if not _manager(request).store.cancel_background_task(task_id):
        raise HTTPException(status_code=404, detail="任务不存在或已结束")
    return {"task_id": task_id, "status": "cancelled"}


@router.post("/sessions/{session_id}/tasks/continue")
def continue_session_tasks(session_id: str, request: Request) -> dict[str, Any]:
    """立即处理该会话已就绪的续跑项（正常由后台轮询线程自动做）。"""
    manager = _manager(request)
    count = manager.turn_scheduler.run_once(session_id=session_id)
    return {"processed": count}


@router.post("/sessions/{session_id}/reset", status_code=204)
def reset_session(session_id: str, request: Request) -> None:
    _manager(request).reset(session_id)


@router.delete("/sessions/{session_id}", status_code=204)
def delete_session(session_id: str, request: Request) -> None:
    if not _manager(request).delete(session_id):
        raise HTTPException(status_code=404, detail="会话不存在")


def _resolve_static_dir(
    static_dir: str | Path | _AutoStatic | None,
) -> Path | None:
    if static_dir is _AUTO_STATIC:
        return default_static_dir()
    if static_dir is None:
        return None
    return Path(static_dir)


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
    app = FastAPI(title="mini-agent", version=_APP_VERSION)
    if manager is None:
        settings = load_settings()
        manager = SessionManager(
            store=SqliteHistoryStore(db_path),
            settings=settings,
            default_workspace_root=Path.cwd(),
            allowed_workspace_roots=settings.workspace_allowed_roots,
        )
    # 确保至少有一个工作区并把历史遗留会话迁入默认工作区。
    manager.bootstrap_workspaces()
    app.state.sessions = manager
    app.state.security = security if security is not None else SecurityConfig()

    app.include_router(router)

    directory = _resolve_static_dir(static_dir)
    if directory is not None and directory.is_dir():
        app.mount(
            "/",
            _NoCacheStaticFiles(directory=directory, html=True),
            name="web",
        )

    app.add_middleware(SecurityMiddleware, config=app.state.security)
    return app


def _sse(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
