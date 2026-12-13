"""内置工具。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .base import Tool


@dataclass(kw_only=True)
class EchoTool(Tool):
    name: str = "echo"
    description: str = "Echo back the given text"
    parameters: dict[str, Any] = field(
        default_factory=lambda: {
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": "The text to echo back",
                }
            },
            "required": ["text"],
        }
    )

    def __call__(self, params: dict[str, Any]) -> str:
        return str(params.get("text", ""))
