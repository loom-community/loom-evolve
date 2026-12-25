"""Built-in RSI task-set v1 and zero-credential deterministic helpers."""
from __future__ import annotations

from collections import Counter
from typing import Any, cast

from loom.workflow import EdgeSpec, NodeBase, SpecMetadata, WorkflowSpec
from loom.workflow.nodes import BudgetSpec

from .protocols import Task, ToolSpec
from .tasks import BuiltinTask, ToolTaskOutput, execute_tool_plan, public_tasks

_READ_TOOLS = (
    ToolSpec("orders.page", "Read one immutable page of orders"),
    ToolSpec("customers.get", "Read customer tier; transient failures are retryable"),
    ToolSpec("pricing.discount", "Calculate discount from resolved amount and tier"),
)


class BuiltinSuiteV1:
    """Sixty tasks: dev 30, validation 15, and separately loaded sealed 15."""

    def __init__(self) -> None:
        self._public = tuple(public_tasks())

    def tasks(self, split: str) -> list[Task]:
        if split not in {"dev", "validation", "sealed"}:
            raise ValueError(f"unknown split: {split}")
        if split == "sealed":
            from .sealed.tasks import sealed_tasks
            return cast(list[Task], list(sealed_tasks()))
        return cast(list[Task], [task for task in self._public if task.split == split])

    def allowed_tools(self) -> list[ToolSpec]:
        return list(_READ_TOOLS)

    def seed_specs(self) -> list[WorkflowSpec]:
        prompts = (
            "Extract target fields; honor latest updates, units, and explicit nulls.",
            "Use approved tools, follow pagination and retry transient failures once.",
            "Return a minimal unified diff that repairs both defects.",
            "Plan, validate every field, then return only the requested result.",
        )
        return [WorkflowSpec(
            name=f"rsi_v1_seed_{index + 1}", description="Hand-designed RSI v1 seed",
            metadata=SpecMetadata(tags=["rsi", "seed", "v1"]),
            nodes=[NodeBase(id="answer", type="llm", config={
                "model": {"name": "scripted"}, "prompt": {"user": prompt}})], entry="answer")
                for index, prompt in enumerate(prompts)]

    def tool_workflow_spec(self) -> WorkflowSpec:
        """A real multi-node topology whose tool nodes can be evolved within the whitelist."""
        nodes = [NodeBase(id=f"step-{index}", type="skill", config={"tool": name},
                          budget=BudgetSpec(max_steps=1))
                 for index, name in enumerate(("orders.page", "orders.page", "customers.get",
                                               "customers.get", "pricing.discount"), 1)]
        edges = [EdgeSpec(source=f"step-{index}", target=f"step-{index + 1}") for index in range(1, 5)]
        return WorkflowSpec(name="rsi_v1_tool_workflow", nodes=nodes, edges=edges, entry="step-1")

    def composition(self) -> dict[str, dict[str, int]]:
        return {split: dict(Counter(task.category for task in self.tasks(split)))
                for split in ("dev", "validation", "sealed")}


# Compatibility name for the public first-round API; semantics are now task-set v1.
BuiltinSuiteV0 = BuiltinSuiteV1


def scripted_baseline_output(task: Task, seed: int) -> dict[str, Any] | ToolTaskOutput:
    """Credential-free smoke policy, not an R2 calibration or real-model run."""
    if not isinstance(task, BuiltinTask):
        raise TypeError("builtin baseline only supports BuiltinTask")
    if task.category == "extraction":
        return {"seed": seed, "answer": task.expected(seed)}
    if task.category == "tool_workflow":
        return execute_tool_plan(task.id, seed)
    return {"seed": seed, "patch": ""}


def calibrate_scripted_baseline(suite: BuiltinSuiteV1 | None = None, seed: int = 17) -> dict[str, Any]:
    """Legacy deterministic smoke summary; does not call or calibrate a model."""
    tasks = [task for split in ("dev", "validation") for task in (suite or BuiltinSuiteV1()).tasks(split)]
    results = [task.check(scripted_baseline_output(task, seed)) for task in tasks]
    successes = sum(result.success for result in results)
    return {"successes": successes, "total": len(results), "success_rate": successes / len(results),
            "mean_score": sum(result.score for result in results) / len(results), "model_calls": 0}
