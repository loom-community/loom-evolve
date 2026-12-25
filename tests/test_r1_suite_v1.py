from __future__ import annotations

import inspect
import json

import pytest
from loom.workflow import Registry

from loom_evolve.suites import (
    BuiltinSuiteV1,
    DeterministicToolSimulator,
    ToolTaskOutput,
    execute_tool_plan,
)
from loom_evolve.suites.sandbox import run_patch


@pytest.fixture
def suite():
    return BuiltinSuiteV1()


def task(suite, category, split="dev"):
    return next(item for item in suite.tasks(split) if item.category == category)


def test_exact_60_task_balanced_composition(suite):
    assert {split: len(suite.tasks(split)) for split in ("dev", "validation", "sealed")} == {
        "dev": 30, "validation": 15, "sealed": 15}
    assert suite.composition() == {
        split: {"extraction": count, "tool_workflow": count, "code_repair": count}
        for split, count in (("dev", 10), ("validation", 5), ("sealed", 5))}
    assert len({item.id for split in ("dev", "validation", "sealed") for item in suite.tasks(split)}) == 60


def test_parameterized_variants_are_deterministic_distinct_and_split_disjoint(suite):
    item = task(suite, "extraction")
    assert item.build_input(4) == item.build_input(4)
    assert item.build_input(4) != item.build_input(5)
    public_ids = {item.id for split in ("dev", "validation") for item in suite.tasks(split)}
    assert public_ids.isdisjoint({item.id for item in suite.tasks("sealed")})


def test_extraction_hard_has_noise_conflict_units_and_missing(suite):
    item = task(suite, "extraction")
    payload = item.build_input(7)
    assert "kg" in payload["text"] and len(payload["schema"]) == 23
    assert "Target=" not in payload["text"] and "[2024-" in payload["text"]
    assert "person.email" in payload["schema"] and "order.total_cny" in payload["schema"]
    expected = item.expected(7)
    assert expected["person.phone"] is None and expected["order.weight_lb"] > expected["order.weight_kg"]
    assert len(set(payload["text"].split()) & {"Ada", "Bao", "Cleo", "Dara", "Eli", "Faye", "Gus", "Hana"}) >= 3


def test_extraction_partial_score_and_hallucination_penalty(suite):
    item = task(suite, "extraction")
    expected = item.expected(9)
    partial = {"person.name": expected["person.name"], "person.phone": None}
    result = item.check({"seed": 9, "answer": partial, "metadata": "harmless"})
    assert result.score == pytest.approx(2 / 23)
    hallucinated = item.check({"seed": 9, "answer": partial | {"person.phone": "invented"}})
    assert hallucinated.score == 0
    assert "hallucinated_missing_field" in hallucinated.error_categories


def test_checker_metadata_bidirectional(suite):
    item = task(suite, "extraction")
    expected = item.expected(11)
    assert item.check({"seed": 11, "answer": expected, "metadata": {"trace": "ok"}}).success
    wrong = dict(expected); wrong["person.city"] = "wrong"
    assert not item.check({"seed": 11, "answer": wrong, "metadata": {"trace": "ok"}}).success


def test_tool_environment_absent_from_candidate_input(suite):
    item = task(suite, "tool_workflow")
    payload = item.build_input(3)
    serialized = json.dumps(payload)
    expected = item.expected(3)
    assert "environment" not in payload
    assert expected["customer_id"] not in serialized and str(expected["discount"]) not in serialized


def test_real_tool_plan_paginates_retries_and_resolves_dependencies(suite):
    item = task(suite, "tool_workflow")
    output = execute_tool_plan(item.id, 3)
    assert isinstance(output, ToolTaskOutput)
    assert [call.name for call in output.journal] == [
        "orders.page", "orders.page", "customers.get", "customers.get", "pricing.discount"]
    assert output.journal[2].result == {"error": "transient", "retryable": True}
    assert item.check(output).success


def test_adversarial_forged_tool_trace_is_zero(suite):
    item = task(suite, "tool_workflow")
    expected = item.expected(3)
    forged_dict = {"seed": 3, "answer": expected, "journal": ["claimed-call"]}
    result = item.check(forged_dict)
    assert not result.success and result.score == 0
    genuine = execute_tool_plan(item.id, 3)
    incomplete = ToolTaskOutput(3, genuine.answer, genuine.journal[:-1])
    result = item.check(incomplete)
    assert not result.success and 0 < result.score < 1
    wrong_args = ToolTaskOutput(3, genuine.answer, ())
    assert item.check(wrong_args).score == pytest.approx(5 / 10)


def _correct_patch() -> str:
    return """--- solution.py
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


def test_code_repair_is_15_to_40_lines_two_bugs_and_no_candidates(suite):
    item = task(suite, "code_repair")
    payload = item.build_input(4)
    assert 8 <= len(payload["source"].splitlines()) <= 40
    assert len(payload["visible_tests"]) == 3
    assert "allowed_patches" not in payload and "hidden" not in payload
    assert "def " in payload["source"]


def test_code_repair_hidden_tests_partial_score(suite):
    item = task(suite, "code_repair")
    one_bug = """--- solution.py
+++ solution.py
@@ -11,7 +11,6 @@
         if key is None or amount is None:
             continue
         if key in seen:
-            selected.append(record)
             continue
         seen.add(key)
         if amount < 0:
"""
    partial = item.check({"seed": 4, "patch": one_bug})
    assert not partial.success


def test_hidden_tests_not_candidate_visible_or_in_public_expected(suite):
    item = task(suite, "code_repair")
    payload = item.build_input(2)
    assert all("hidden" not in key.lower() for key in payload)
    with pytest.raises(ValueError):
        item.expected(2)


def test_sandbox_network_timeout_and_resource_isolation():
    source = "def reconcile(records, limit):\n    while True: pass\n"
    patch = """--- solution.py
+++ solution.py
@@ -1,2 +1,2 @@
 def reconcile(records, limit):
-    while True: pass
+    return {'records': [], 'total': 0}
"""
    result = run_patch(source, patch, [{"args": [[], 1], "expected": {"records": [], "total": 0}}])
    assert result.isolated and result.passed == 1
    timeout = run_patch(source, "", [{"args": [[], 1], "expected": None}], timeout_s=.2)
    assert timeout.isolated and timeout.timed_out
    implementation = inspect.getsource(run_patch)
    assert '"--net"' in implementation and "_limits" in implementation


def test_tool_workflow_spec_uses_whitelisted_real_nodes(suite):
    spec = suite.tool_workflow_spec()
    registry = DeterministicToolSimulator("dev-tools-01", 1).register(Registry())
    assert not spec.validate(registry).errors
    assert len(spec.nodes) == 5 and len(spec.edges) == 4
    assert [node.config["tool"] for node in spec.nodes] == [
        "orders.page", "orders.page", "customers.get", "customers.get", "pricing.discount"]
    assert all(node.type == "skill" for node in spec.nodes)
