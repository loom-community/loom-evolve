from __future__ import annotations

from pathlib import Path

from loom_evolve.suites import BuiltinSuiteV1, ToolTaskOutput, execute_tool_plan
from loom_evolve.suites.sandbox import _apply_unified_patch
from loom_evolve.suites.tasks import _BUGGY_RECONCILE, _repair_variant

_HEADER_PATCH = """--- solution.py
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


def _apply(tmp_path: Path, patch: str) -> bool:
    (tmp_path / "solution.py").write_text(_BUGGY_RECONCILE, encoding="utf-8")
    return _apply_unified_patch(tmp_path, patch)


def test_patch_correct_header_applies(tmp_path):
    assert _apply(tmp_path, _HEADER_PATCH)


def test_patch_markdown_fence_applies(tmp_path):
    assert _apply(tmp_path, "```diff\n" + _HEADER_PATCH + "```")


def test_patch_a_b_prefix_applies(tmp_path):
    ab = _HEADER_PATCH.replace("--- solution.py", "--- a/solution.py").replace(
        "+++ solution.py", "+++ b/solution.py")
    assert _apply(tmp_path, ab)


def test_patch_wrong_semantics_still_fails_checker():
    item = next(t for t in BuiltinSuiteV1().tasks("dev") if t.category == "code_repair")
    # seed 4 -> reconcile template; a patch that only removes the duplicate append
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
    result = item.check({"seed": 4, "patch": one_bug})
    assert not result.success


def test_repair_fixture_varies_by_seed_and_task():
    signatures = set()
    for task_index in range(4):
        for seed in range(4):
            source, visible, hidden, _entry = _repair_variant(task_index, seed)
            signatures.add(source.splitlines()[0])
            assert len(visible) == 3 and len(hidden) >= 10
    assert len(signatures) >= 4


def test_extraction_has_computed_missing_and_distractor():
    item = next(t for t in BuiltinSuiteV1().tasks("dev") if t.category == "extraction")
    payload = item.build_input(7)
    expected = item.expected(7)
    assert len(expected) == 23
    assert expected["person.phone"] is None and expected["person.email"] is None
    assert expected["order.weight_lb"] == round(expected["order.weight_kg"] * 2.20462, 2)
    assert isinstance(expected["order.total_cny"], (int, float)) and expected["order.total_cny"] > 0
    assert "Target=" not in payload["text"]


def test_tool_partial_credit_and_forged_zero():
    item = next(t for t in BuiltinSuiteV1().tasks("dev") if t.category == "tool_workflow")
    genuine = execute_tool_plan(item.id, 3)
    assert item.check(genuine).success
    incomplete = ToolTaskOutput(3, genuine.answer, genuine.journal[:3])
    partial = item.check(incomplete)
    assert not partial.success and 0 < partial.score < 1
    forged = item.check({"seed": 3, "answer": genuine.answer, "journal": ["fake"]})
    assert forged.score == 0 and not forged.success
