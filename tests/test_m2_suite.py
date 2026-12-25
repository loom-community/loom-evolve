from __future__ import annotations

import subprocess
import sys

import pytest

from loom_evolve.suites import BuiltinSuiteV1, execute_tool_plan, scripted_baseline_output


def test_suite_has_exact_split_counts():
    suite = BuiltinSuiteV1()
    assert {split: len(suite.tasks(split)) for split in ("dev", "validation", "sealed")} == {
        "dev": 30, "validation": 15, "sealed": 15}


def test_suite_has_exact_category_counts():
    suite = BuiltinSuiteV1()
    totals = {category: 0 for category in ("extraction", "tool_workflow", "code_repair")}
    for split in ("dev", "validation", "sealed"):
        for category, count in suite.composition()[split].items():
            totals[category] += count
    assert totals == {"extraction": 20, "tool_workflow": 20, "code_repair": 20}


def test_split_composition_is_preregistered():
    assert BuiltinSuiteV1().composition() == {
        "dev": {"extraction": 10, "tool_workflow": 10, "code_repair": 10},
        "validation": {"extraction": 5, "tool_workflow": 5, "code_repair": 5},
        "sealed": {"extraction": 5, "tool_workflow": 5, "code_repair": 5},
    }


def test_parameterized_variants_are_deterministic_and_change():
    task = BuiltinSuiteV1().tasks("dev")[0]
    assert task.build_input(4) == task.build_input(4)
    assert task.build_input(4) != task.build_input(5)


def test_variants_replay_across_processes():
    code = "from loom_evolve.suites import BuiltinSuiteV1; import json; print(json.dumps(BuiltinSuiteV1().tasks('dev')[0].build_input(41), sort_keys=True))"
    first = subprocess.check_output([sys.executable, "-c", code], text=True)
    second = subprocess.check_output([sys.executable, "-c", code], text=True)
    assert first == second


@pytest.mark.parametrize("category", ["extraction", "tool_workflow"])
def test_deterministic_checker_accepts_correct_output(category):
    task = next(task for task in BuiltinSuiteV1().tasks("dev") if task.category == category)
    output = execute_tool_plan(task.id, 3) if category == "tool_workflow" else scripted_baseline_output(task, 3)
    result = task.check(output)
    assert result.success and result.score == 1


def test_checker_rejects_invalid_output_with_categories():
    task = BuiltinSuiteV1().tasks("dev")[0]
    result = task.check({"seed": 1, "answer": {}})
    assert not result.success and result.score == 0 and result.error_categories


def test_partial_extraction_score_is_field_level():
    task = BuiltinSuiteV1().tasks("dev")[0]
    expected = task.expected(9)
    result = task.check({"seed": 9, "answer": {"person.name": expected["person.name"]}})
    assert not result.success and result.score == pytest.approx(1 / 23)


def test_allowed_tools_are_read_only_and_unique():
    tools = BuiltinSuiteV1().allowed_tools()
    assert tools and len({tool.name for tool in tools}) == len(tools)
    assert all(tool.side_effect == "read" for tool in tools)


def test_four_manual_seed_specs_validate():
    specs = BuiltinSuiteV1().seed_specs()
    assert len(specs) == 4 and len({spec.name for spec in specs}) == 4
    assert all(not spec.validate().errors for spec in specs)


def test_sealed_module_is_lazy_and_separate():
    code = "from loom_evolve.suites import BuiltinSuiteV1; BuiltinSuiteV1().tasks('dev'); import sys; print('loom_evolve.suites.sealed.tasks' in sys.modules)"
    assert subprocess.check_output([sys.executable, "-c", code], text=True).strip() == "False"


def test_scripted_smoke_uses_no_model_calls():
    from loom_evolve.suites import calibrate_scripted_baseline
    result = calibrate_scripted_baseline(seed=17)
    assert result["total"] == 45 and result["model_calls"] == 0


def test_unknown_split_rejected():
    with pytest.raises(ValueError, match="unknown split"):
        BuiltinSuiteV1().tasks("train")
