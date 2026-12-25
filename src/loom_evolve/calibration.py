"""R2 real-model calibration runner helpers (task-set v1, checker semantics unchanged)."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Any

from .suites.tasks import BuiltinTask, DeterministicToolSimulator, ToolTaskOutput

Complete = Callable[..., str]


@dataclass(frozen=True)
class DifficultyKnobs:
    """Model-facing difficulty only; never alters checker semantics or sealed data."""

    extraction_noise: int = 0
    tool_max_steps: int = 8
    extraction_max_tokens: int = 600
    repair_max_tokens: int = 1200


_REF = re.compile(r"^(\d+)\.(.+)$")


def resolve_ref(ref: str, results: list[dict[str, Any]]) -> Any:
    match = _REF.match(ref)
    if not match or int(match.group(1)) >= len(results):
        raise KeyError(ref)
    value: Any = results[int(match.group(1))]
    for part in match.group(2).split("."):
        index = re.match(r"^([^\[]+)\[(\d+)\]$", part)
        if index:
            value = value[index.group(1)][int(index.group(2))]
        else:
            value = value[part]
    return value


def _resolve_args(arguments: dict[str, Any], results: list[dict[str, Any]]) -> dict[str, Any]:
    resolved = {}
    for key, value in arguments.items():
        if isinstance(value, dict) and set(value) == {"ref"}:
            resolved[key] = resolve_ref(value["ref"], results)
        else:
            resolved[key] = value
    return resolved


def run_tool_plan(
    task: BuiltinTask, seed: int, plan: dict[str, Any], *, max_steps: int
) -> ToolTaskOutput:
    simulator = DeterministicToolSimulator(task.id, seed)
    results: list[dict[str, Any]] = []
    try:
        calls = plan.get("calls", [])
        if not isinstance(calls, list) or len(calls) > max_steps:
            return ToolTaskOutput(seed, {}, ())
        for call in calls:
            if len(simulator.journal) >= max_steps:
                return ToolTaskOutput(seed, {}, simulator.journal)
            arguments = _resolve_args(call.get("arguments", {}), results)
            result = simulator.call(call["tool"], arguments)
            if call.get("retry_on_transient") and result.get("retryable"):
                if len(simulator.journal) >= max_steps:
                    return ToolTaskOutput(seed, {}, simulator.journal)
                result = simulator.call(call["tool"], arguments)
            results.append(result)
        answer = _resolve_args(plan.get("answer", {}), results)
        return ToolTaskOutput(seed, answer, simulator.journal)
    except (AttributeError, KeyError, IndexError, TypeError, ValueError):
        return ToolTaskOutput(seed, {}, simulator.journal)


def _payload(task: BuiltinTask, seed: int, knobs: DifficultyKnobs) -> dict[str, Any]:
    payload = task.build_input(seed)
    if task.category == "extraction" and knobs.extraction_noise:
        noise = " ".join(
            f"Irrelevant note {i}: unrelated value {i * 7}." for i in range(knobs.extraction_noise)
        )
        payload = dict(payload, text=payload["text"] + " " + noise)
    return payload


FORMATS = {
    "extraction": "Return answer with literal schema keys. Round pounds to two decimals.",
    "code_repair": "Return patch as a unified diff string with solution.py headers (-p0).",
    "tool_workflow": (
        "Return calls (array of {tool,arguments,retry_on_transient?:boolean}) and answer "
        "(object with order_id,customer_id,amount,tier,discount). Tool signatures: "
        "orders.page(page) -> {orders:[{id,customer_id,amount}],next_page} starting at 1, "
        "customers.get(customer_id) -> {tier}, pricing.discount(amount,tier) -> {discount}. "
        'In arguments and answer use {"ref":"0.items[0].field"} to read a prior result '
        "(zero-based call index, auto-retry replaces the result). Maximum 8 steps including retries."
    ),
}


def evaluate_task(
    task: BuiltinTask,
    seed: int,
    prompt: str,
    complete: Complete,
    knobs: DifficultyKnobs,
    *,
    repair: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    payload = _payload(task, seed, knobs)
    request = (
        f"Workflow: {prompt}\nSolve the task. Return one JSON object only, including the "
        f"original integer seed. {FORMATS[task.category]}\nTask: {json.dumps(payload, sort_keys=True)}"
    )
    limit = (
        knobs.repair_max_tokens if task.category == "code_repair" else knobs.extraction_max_tokens
    )
    text = complete(request, max_tokens=limit)
    try:
        output: Any = json.loads(text)
    except (ValueError, RecursionError):
        output = {}
    if (
        not isinstance(output, dict)
        or type(output.get("seed")) is not int
        or output["seed"] != seed
    ):
        output = {}
    if task.category == "tool_workflow":
        output = run_tool_plan(task, seed, output, max_steps=knobs.tool_max_steps)
    if task.category == "code_repair" and repair:
        result = repair(task, seed, output)
    else:
        result = task.check(output)
    return {
        "task": task.id,
        "split": task.split,
        "category": task.category,
        "seed": seed,
        "journal": [asdict(c) for c in output.journal]
        if isinstance(output, ToolTaskOutput)
        else [],
        "success": bool(result.success),
        "score": float(result.score),
        "errors": list(result.error_categories),
    }


def _rate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(rows)
    successes = sum(r["success"] for r in rows)
    return {
        "successes": successes,
        "total": total,
        "rate": successes / total if total else 0.0,
        "mean_score": sum(r["score"] for r in rows) / total if total else 0.0,
    }


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    seeds = sorted({r["seed_index"] for r in rows})
    per_seed = {}
    for index in seeds:
        subset = [r for r in rows if r["seed_index"] == index]
        entry = _rate(subset)
        entry["by_split"] = {
            s: _rate([r for r in subset if r["split"] == s]) for s in ("dev", "validation")
        }
        entry["by_category"] = {
            c: _rate([r for r in subset if r["category"] == c])
            for c in ("extraction", "tool_workflow", "code_repair")
        }
        per_seed[index] = entry
    best = (
        max(seeds, key=lambda i: (per_seed[i]["rate"], per_seed[i]["mean_score"], -i))
        if seeds
        else None
    )
    pooled_category = {
        c: _rate([r for r in rows if r["category"] == c])
        for c in ("extraction", "tool_workflow", "code_repair")
    }
    scores = [per_seed[i]["mean_score"] for i in seeds]
    return {
        "per_seed": per_seed,
        "best_seed_index": best,
        "pooled_category": pooled_category,
        "seed_score_spread": (max(scores) - min(scores)) if scores else 0.0,
        "total_task_runs": len(rows),
        "total_cost": sum(r.get("cost", 0.0) for r in rows),
    }


def calibration_gates(summary: dict[str, Any]) -> dict[str, Any]:
    best = summary["best_seed_index"]
    gates: dict[str, Any] = {
        "complete": set(summary["per_seed"]) == set(range(4))
        and all(
            s["by_split"]["dev"]["total"] == 30
            and s["by_split"]["validation"]["total"] == 15
            and all(c["total"] == 15 for c in s["by_category"].values())
            for s in summary["per_seed"].values()
        )
    }
    if best is None:
        return {
            "best_seed_success_in_range": False,
            "category_success_in_range": False,
            "seed_score_spread": False,
            "passed": False,
        }
    best_rate = summary["per_seed"][best]["rate"]
    gates["best_seed_success_in_range"] = 0.35 <= best_rate <= 0.60
    categories = ("extraction", "tool_workflow", "code_repair")
    best_cat = all(
        0.20 <= summary["per_seed"][best]["by_category"][c]["rate"] <= 0.80 for c in categories
    )
    pooled_cat = all(0.20 <= summary["pooled_category"][c]["rate"] <= 0.80 for c in categories)
    gates["category_success_in_range"] = best_cat and pooled_cat
    gates["seed_score_spread"] = summary["seed_score_spread"] >= 0.05
    gates["passed"] = all(gates.values())
    return gates
