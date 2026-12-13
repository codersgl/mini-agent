"""Web 接口层：FastAPI 适配，仅做 HTTP 与会话管理。"""

from .app import create_app
from .sessions import Session, SessionManager

__all__ = ["Session", "SessionManager", "create_app"]
