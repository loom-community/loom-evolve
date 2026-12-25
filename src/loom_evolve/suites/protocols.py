"""Public deterministic task-suite contracts for RSI evaluation."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Protocol

from loom.workflow import WorkflowSpec

Split = Literal["dev", "validation", "sealed"]
Category = Literal["extraction", "tool_workflow", "code_repair"]


@dataclass(frozen=True)
class TaskResult:
    success: bool
    score: float
    error_categories: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not 0.0 <= self.score <= 1.0:
            raise ValueError("task score must be within [0, 1]")


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    side_effect: Literal["read"] = "read"


class Task(Protocol):
    id: str
    split: Split
    category: Category

    def build_input(self, seed: int) -> dict[str, Any]: ...

    def check(self, output: Any) -> TaskResult: ...


class TaskSuite(Protocol):
    def tasks(self, split: str) -> list[Task]: ...

    def allowed_tools(self) -> list[ToolSpec]: ...

    def seed_specs(self) -> list[WorkflowSpec]: ...
