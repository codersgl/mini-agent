# 新增工具规范

本目录定义 Agent 的工具协议与注册表。新增工具时，严格遵循以下约定。

## 1. 契约

每个工具都是 `Tool`（`base.py`）的 `@dataclass(kw_only=True)` 子类，需提供：

| 字段 | 要求 |
| --- | --- |
| `name` | 唯一、非空、`snake_case`（注册表会校验非空） |
| `description` | 面向模型的一句话说明：工具做什么、何时使用 |
| `parameters` | 合法的 JSON Schema `object`，属性要有 `description` |

`__call__(self, params: dict[str, Any]) -> str` 是唯一执行入口：

- **必须返回 `str`**。结果会原样写入 `ToolResponse.content` 回传给模型。
- **失败就抛出带清晰信息的异常**。`Agent._execute` 会把异常转成
  `Tool '<name>' failed: <exc>` 交给模型，不要吞异常或返回错误字符串。
- **不要把 `params` 当作可信输入**：模型可能漏传或传错类型，先校验再使用。
- **后台任务工具**用类属性 `task_mode` 标记：`"notify"` 表示「提交即回执」（需实现
  `submitted_ack(task_id) -> str`，如 `background_bash`）；`"resume"` 表示挂起型
  （如 `background_bash_wait`）。旧写法 `schedules_task=True` / `deferred=True` 仍兼容。
  二者都由 `Agent` 通过接口层注入的 `DeferredTaskPort` 调度，`__call__` 不应被直接调用
  （当前未启用时抛 RuntimeError）。

## 2. 模板

```python
"""示例：两数相加。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .base import Tool


@dataclass(kw_only=True)
class AddTool(Tool):
    name: str = "add"
    description: str = "Add two numbers and return the sum."
    parameters: dict[str, Any] = field(
        default_factory=lambda: {
            "type": "object",
            "properties": {
                "a": {"type": "number", "description": "Left operand"},
                "b": {"type": "number", "description": "Right operand"},
            },
            "required": ["a", "b"],
        }
    )

    def __call__(self, params: dict[str, Any]) -> str:
        try:
            return str(params["a"] + params["b"])
        except KeyError as exc:
            raise ValueError(f"缺少参数: {exc.args[0]}") from exc
```

> `parameters` 是可变默认值，**必须用 `field(default_factory=...)`**；
> 直接写 `parameters: dict = {...}` 会让 dataclass 报错。

## 3. 注册

在 `tools/__init__.py` 的 `default_registry()` 中注册新实例：

```python
def default_registry() -> ToolRegistry:
    registry = ToolRegistry()
    registry.register(EchoTool())
    registry.register(AddTool())  # 新增
    return registry
```

- 不要引入模块级全局注册表；`default_registry()` 每次返回独立实例。
- 工具较多时可拆到独立模块，并提供 `register_<domain>(registry)` 函数，
  由 `default_registry()` 统一调用。

## 4. 硬性约束

- 核心代码（`src/mini_agent/` 除 `interfaces/`）**禁止** `print` / `input`。
- 避免模块级可变状态与 import 期的网络/文件副作用。
- 保持无副作用或副作用最小；有外部依赖时在 `description` 与文档中说明。
- 遵循现有风格：`from __future__ import annotations`、完整类型注解、
  `ruff` 行宽 88。

## 5. 测试

在 `tests/` 下用 `unittest` 添加不依赖网络的单元测试，直接构造工具并调用：

```python
import unittest

from mini_agent.tools import AddTool


class AddToolTest(unittest.TestCase):
    def test_adds_numbers(self) -> None:
        self.assertEqual(AddTool()({"a": 1, "b": 2}), "3")

    def test_missing_param_raises(self) -> None:
        with self.assertRaises(ValueError):
            AddTool()({"a": 1})
```

## 6. 交付检查清单

- [ ] `name` 唯一、非空，且未与已有工具冲突
- [ ] `description`、`parameters` 能让人（和模型）准确理解用法
- [ ] `__call__` 返回 `str`，错误以异常抛出且信息可读
- [ ] 已在 `default_registry()` 中注册
- [ ] 新增了覆盖正常与异常路径的单元测试
- [ ] `uv run python -m unittest discover -s tests -v` 通过
