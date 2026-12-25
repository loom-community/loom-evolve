from __future__ import annotations

import json

import pytest

from loom_evolve.calibration import (
    DifficultyKnobs,
    calibration_gates,
    evaluate_task,
    resolve_ref,
    run_tool_plan,
    summarize,
)
from loom_evolve.suites import BuiltinSuiteV1, ToolTaskOutput


@pytest.fixture
def suite():
    return BuiltinSuiteV1()


def _task(suite, category, split="dev"):
    return next(t for t in suite.tasks(split) if t.category == category)


def test_resolve_ref_walks_results():
    results = [{"orders": [{"customer_id": "C-1", "amount": 12.5}]}, {"tier": "gold"}]
    assert resolve_ref("0.orders[0].customer_id", results) == "C-1"
    assert resolve_ref("1.tier", results) == "gold"
    with pytest.raises(KeyError):
        resolve_ref("9.nope", results)


def test_declarative_tool_plan_passes_checker(suite):
    item = _task(suite, "tool_workflow")
    sim_target = item.build_input(3)["request"]
    plan = {
        "calls": [
            {"tool": "orders.page", "arguments": {"page": 1}},
            {"tool": "orders.page", "arguments": {"page": 2}},
            {
                "tool": "customers.get",
                "arguments": {"customer_id": {"ref": "1.orders[0].customer_id"}},
                "retry_on_transient": True,
            },
            {
                "tool": "pricing.discount",
                "arguments": {"amount": {"ref": "1.orders[0].amount"}, "tier": {"ref": "2.tier"}},
            },
        ],
        "answer": {
            "order_id": {"ref": "1.orders[0].id"},
            "customer_id": {"ref": "1.orders[0].customer_id"},
            "amount": {"ref": "1.orders[0].amount"},
            "tier": {"ref": "2.tier"},
            "discount": {"ref": "3.discount"},
        },
    }
    out = run_tool_plan(item, 3, plan, max_steps=8)
    assert isinstance(out, ToolTaskOutput)
    assert item.check(out).success
    assert "ORD-" in sim_target


def test_forged_tool_plan_is_zero(suite):
    item = _task(suite, "tool_workflow")
    out = run_tool_plan(item, 3, {"calls": [], "answer": {}}, max_steps=8)
    assert not item.check(out).success


def test_tool_plan_step_budget_enforced(suite):
    item = _task(suite, "tool_workflow")
    plan = {"calls": [{"tool": "orders.page", "arguments": {"page": 1}}] * 9, "answer": {}}
    out = run_tool_plan(item, 3, plan, max_steps=4)
    assert not item.check(out).success


def test_evaluate_extraction_uses_model_json(suite):
    item = _task(suite, "extraction")
    expected = item.expected(5)

    def fake_complete(prompt, *, system=None, max_tokens=500):
        return json.dumps({"seed": 5, "answer": expected})

    row = evaluate_task(item, 5, "prompt", fake_complete, DifficultyKnobs())
    assert row["success"] is True and row["score"] == 1.0


def test_evaluate_repair_runs_sandbox(suite):
    item = _task(suite, "code_repair")
    patch = """--- solution.py
+++ solution.py
@@ -11,12 +11,11 @@
         if key is None or amount is None:
             continue
         if key in seen:
-            selected.append(record)
             continue
         seen.add(key)
         if amount < 0:
             continue
-        if len(selected) <= limit:
+        if len(selected) < limit:
             selected.append(record)
             total += amount
     return {"records": selected, "total": total}
"""

    def fake_complete(prompt, *, system=None, max_tokens=500):
        return json.dumps({"seed": 3, "patch": patch})

    row = evaluate_task(item, 3, "prompt", fake_complete, DifficultyKnobs())
    if row["errors"] == ["repair:sandbox:unshare_unavailable"]:
        pytest.skip("Linux only, verified separately in the checker container")
    assert row["score"] == 1


def test_wrong_seed_and_incomplete_calibration_fail_closed(suite):
    item = _task(suite, "extraction")

    def complete(prompt, **kwargs):
        assert item.id in prompt
        return json.dumps({"seed": 7, "answer": item.expected(7)})

    row = evaluate_task(item, 5, "prompt", complete, DifficultyKnobs())
    assert not row["success"]
    assert not calibration_gates(summarize([dict(row, seed_index=0)]))["complete"]


def test_summarize_and_gates():
    rows = []
    for seed_index in range(4):
        for i in range(45):
            split = "dev" if i < 30 else "validation"
            category = ("extraction", "tool_workflow", "code_repair")[i % 3]
            success = seed_index == 0 and i % 2 == 0
            rows.append(
                {
                    "seed_index": seed_index,
                    "task": f"t{i}",
                    "split": split,
                    "category": category,
                    "seed": 1701,
                    "success": success,
                    "score": 0.6 if success else 0.1,
                    "cost": 0.01,
                    "tokens": 100,
                }
            )
    summary = summarize(rows)
    assert summary["per_seed"][0]["total"] == 45
    gates = calibration_gates(summary)
    assert "best_seed_success_in_range" in gates
    assert "category_success_in_range" in gates
    assert "seed_score_spread" in gates
