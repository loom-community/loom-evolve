"""Sealed v1 task declarations, physically separate from proposer-visible tasks."""
from __future__ import annotations

from ..protocols import Category
from ..tasks import BuiltinTask


def sealed_tasks() -> list[BuiltinTask]:
    groups: tuple[tuple[Category, str], ...] = (
        ("extraction", "extract"), ("tool_workflow", "tools"), ("code_repair", "repair"))
    return [
        BuiltinTask(f"sealed-{prefix}-{index + 1:02d}", "sealed", category, index + 15)
        for category, prefix in groups
        for index in range(5)
    ]
