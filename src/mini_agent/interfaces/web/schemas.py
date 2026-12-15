"""Web 层的请求 / 响应 Pydantic 模型与图片附件校验。

从 ``app.py`` 拆出：app.py 只留路由与装配。
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel, Field, model_validator

from ...core.messages import ImageAttachment


class ImageAttachmentRequest(BaseModel):
    """一条随消息上传的图片（base64，无 data URL 前缀）。"""

    media_type: str = "image/png"
    data: str


# 图片与文本的边界：限制张数、单张大小与允许的 MIME，避免内存被撑爆。
MAX_IMAGES = 4
MAX_IMAGE_BYTES = 3_000_000
ALLOWED_IMAGE_TYPES = frozenset({"image/png", "image/jpeg", "image/gif", "image/webp"})


class ChatRequest(BaseModel):
    # 单条消息上限，避免超大输入撑爆内存 / 上下文。允许为空——只要带有图片。
    message: str = Field(default="", max_length=100_000)
    images: list[ImageAttachmentRequest] = Field(default_factory=list)

    @model_validator(mode="after")
    def _require_text_or_image(self) -> ChatRequest:
        if not self.message.strip() and not self.images:
            raise ValueError("消息内容不能为空")
        return self


def _parse_attachments(images: list[ImageAttachmentRequest]) -> list[ImageAttachment]:
    """校验并转换请求里的图片；非法时抛 400。"""
    if len(images) > MAX_IMAGES:
        raise HTTPException(status_code=400, detail=f"最多支持 {MAX_IMAGES} 张图片")
    attachments: list[ImageAttachment] = []
    for image in images:
        media_type = image.media_type.strip().lower()
        if media_type not in ALLOWED_IMAGE_TYPES:
            raise HTTPException(
                status_code=400, detail=f"不支持的图片类型: {image.media_type}"
            )
        if not image.data:
            continue
        # base64 长度约为原始字节的 4/3，据此估算真实大小。
        if len(image.data) * 3 // 4 > MAX_IMAGE_BYTES:
            raise HTTPException(status_code=400, detail="单张图片过大")
        attachments.append(ImageAttachment(media_type=media_type, data=image.data))
    return attachments


class RegenerateRequest(BaseModel):
    """重新生成最后一条回答；给出 ``message`` 时先改写最后一条用户消息（编辑后重发）。

    ``message`` 为 None 表示原样重跑最后一条用户消息；``images`` 为 None 表示沿用
    原用户消息的图片，给出列表则替换为新图片。
    """

    message: str | None = Field(default=None, max_length=100_000)
    images: list[ImageAttachmentRequest] | None = None


class SessionInfo(BaseModel):
    session_id: str
    title: str | None = None
    workspace_id: str | None = None


class SessionSummaryInfo(BaseModel):
    session_id: str
    title: str | None = None
    updated_at: str | None = None
    workspace_id: str | None = None


class WorkspaceInfo(BaseModel):
    id: str
    name: str
    root: str
    created_at: str | None = None
    updated_at: str | None = None


class WorkspaceCreate(BaseModel):
    name: str = Field(default="", max_length=120)
    root: str = Field(min_length=1, max_length=4096)


class WorkspaceUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class DirectoryEntryInfo(BaseModel):
    name: str
    path: str


class DirectoryListingInfo(BaseModel):
    path: str
    parent: str | None = None
    entries: list[DirectoryEntryInfo] = Field(default_factory=list)
    roots: list[DirectoryEntryInfo] = Field(default_factory=list)
    truncated: bool = False


class FileEntryInfo(BaseModel):
    """`@` 文件提及候选：相对会话工作区根目录的路径与文件名。"""

    path: str
    name: str


class FileSearchInfo(BaseModel):
    entries: list[FileEntryInfo] = Field(default_factory=list)
    truncated: bool = False


class TitleInfo(BaseModel):
    session_id: str
    title: str | None = None


class TitleUpdate(BaseModel):
    title: str


class ContextInfo(BaseModel):
    tokens: int
    limit: int
    percent: float


class ProviderInfo(BaseModel):
    name: str
    base_url: str | None = None
    has_key: bool = False


class SettingsInfo(BaseModel):
    reasoning_effort: str | None
    context_window: int
    model: str
    provider: str
    available_providers: list[ProviderInfo] = Field(default_factory=list)


class SettingsUpdate(BaseModel):
    reasoning_effort: str | None = None
    model: str | None = None
    provider: str | None = None


class ChatResponse(BaseModel):
    content: str
    messages: list[dict[str, Any]]
    usage: ContextInfo
    title: str | None = None
    suspended: bool = False
    task_id: str | None = None
    # 挂起型回合期间收到的消息会排队，等续跑完成后自动送出。
    queued: bool = False
    queue_position: int | None = None


class CompactResponse(BaseModel):
    compacted: bool
    summarized_turns: int
    kept_turns: int
    before: ContextInfo
    after: ContextInfo
    messages: list[dict[str, Any]]
