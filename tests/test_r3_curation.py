from __future__ import annotations

import pytest

from loom_evolve.calibration import calibration_gates, summarize
from loom_evolve.curation import (
    EASY,
    FLAKY,
    IMPOSSIBLE,
    OPTIMIZABLE,
    CurationThresholds,
    classify_tasks,
    curate_tasks,
    curated_calibration,
)


def _runs(task_id, seed_index, successes, runs, scores=None):
    rows = []
    for run_index in range(runs):
        success = run_index < successes
        if scores is not None:
            score = scores[run_index]
        else:
            score = 1.0 if success else 0.0
        rows.append(
            {
                "task": task_id,
                "seed_index": seed_index,
                "success": success,
                "score": score,
            }
        )
    return rows


def _calibration_rows():
    rows = []
    for seed_index in range(4):
        for task_index in range(45):
            split = "dev" if task_index < 30 else "validation"
            category = ("extraction", "tool_workflow", "code_repair")[task_index % 3]
            success = (task_index + seed_index) % 2 == 0
            rows.append(
                {
                    "seed_index": seed_index,
                    "task": f"t{task_index}",
                    "split": split,
                    "category": category,
                    "seed": 1701,
                    "success": success,
                    "score": (0.6 + 0.1 * seed_index) if success else 0.1,
                    "cost": 0.01,
                }
            )
    return rows


def test_all_four_classes_and_filtering_semantics():
    rows = (
        _runs("a-easy", 0, 10, 10)
        + _runs("a-easy", 1, 10, 10)
        + _runs("b-opt", 0, 1, 1)
        + _runs("b-opt", 1, 0, 1)
        + _runs("c-imp", 0, 0, 8)
        + _runs("d-flaky", 0, 5, 10)
    )
    report = curate_tasks(rows)
    assert report["counts"] == {EASY: 1, OPTIMIZABLE: 1, IMPOSSIBLE: 1, FLAKY: 1}
    assert report["removed_tasks"] == {IMPOSSIBLE: ["c-imp"], FLAKY: ["d-flaky"]}
    assert report["kept_tasks"] == ["a-easy", "b-opt"]
    assert report["easy_tasks"] == ["a-easy"]
    assert report["total_tasks"] == 4
    assert report["total_runs"] == len(rows)
    assert report["kept_runs"] == 22
    kept_ids = {row["task"] for row in report["kept_rows"]}
    assert kept_ids == {"a-easy", "b-opt"}
    assert len(report["kept_rows"]) + sum(
        entry["per_candidate"][0]["runs"]
        for task_id, entry in report["classifications"].items()
        if task_id in {"c-imp", "d-flaky"}
    ) == len(rows)
    assert set(report["kept_tasks"]) | set(report["removed_tasks"][IMPOSSIBLE]) | set(
        report["removed_tasks"][FLAKY]
    ) == {"a-easy", "b-opt", "c-imp", "d-flaky"}


def test_easy_boundary_rate_exactly_at_threshold():
    rows = _runs("easy", 0, 10, 10) + _runs("easy", 1, 8, 10)
    entry = classify_tasks(rows)["easy"]
    assert entry["min_candidate_rate"] == pytest.approx(0.8)
    assert entry["flip_rate"] == pytest.approx(0.1)
    assert entry["category"] == EASY


def test_easy_below_threshold_is_optimizable():
    rows = _runs("mid", 0, 10, 10) + _runs("mid", 1, 7, 10)
    entry = classify_tasks(rows)["mid"]
    assert entry["min_candidate_rate"] == pytest.approx(0.7)
    assert entry["category"] == OPTIMIZABLE


def test_mixed_candidates_not_easy_even_if_one_is_perfect():
    rows = _runs("mixed", 0, 1, 1) + _runs("mixed", 1, 0, 1)
    assert classify_tasks(rows)["mixed"]["category"] == OPTIMIZABLE


def test_impossible_boundary_rate_exactly_at_threshold():
    rows = _runs("imp", 0, 1, 20)
    entry = classify_tasks(rows)["imp"]
    assert entry["max_candidate_rate"] == pytest.approx(0.05)
    assert entry["category"] == IMPOSSIBLE


def test_impossible_above_threshold_is_optimizable():
    rows = _runs("hard", 0, 1, 19)
    entry = classify_tasks(rows)["hard"]
    assert entry["max_candidate_rate"] == pytest.approx(1 / 19)
    assert entry["category"] == OPTIMIZABLE


def test_all_zero_is_impossible():
    rows = _runs("zero", 0, 0, 4) + _runs("zero", 1, 0, 4)
    assert classify_tasks(rows)["zero"]["category"] == IMPOSSIBLE


def test_flip_rate_at_threshold_is_flaky():
    rows = _runs("flip", 0, 8, 10)
    entry = classify_tasks(rows)["flip"]
    assert entry["flip_rate"] == pytest.approx(0.2)
    assert entry["flipped_configs"] == 1
    assert entry["repeated_runs"] == 10
    assert entry["category"] == FLAKY


def test_flip_rate_below_threshold_is_not_flaky():
    rows = _runs("stable", 0, 9, 10)
    entry = classify_tasks(rows)["stable"]
    assert entry["flip_rate"] == pytest.approx(0.1)
    assert entry["category"] == EASY


def test_flaky_takes_precedence_over_easy():
    rows = _runs("prio", 0, 10, 10) + _runs("prio", 1, 9, 10)
    thresholds = CurationThresholds(flaky_flip_rate=0.05)
    entry = classify_tasks(rows, thresholds=thresholds)["prio"]
    assert entry["min_candidate_rate"] == pytest.approx(0.9)
    assert entry["category"] == FLAKY


def test_score_variance_flags_flaky_despite_consistent_success():
    rows = _runs("var", 0, 2, 2, scores=[1.0, 0.5])
    entry = classify_tasks(rows)["var"]
    assert entry["max_score_variance"] == pytest.approx(0.0625)
    assert entry["category"] == FLAKY


def test_score_variance_below_threshold_stays_easy():
    rows = _runs("var-ok", 0, 2, 2, scores=[1.0, 0.6])
    entry = classify_tasks(rows)["var-ok"]
    assert entry["max_score_variance"] == pytest.approx(0.04)
    assert entry["category"] == EASY


def test_single_run_configs_cannot_be_flaky():
    rows = _runs("single", 0, 1, 1) + _runs("single", 1, 0, 1)
    entry = classify_tasks(rows)["single"]
    assert entry["repeated_configs"] == 0
    assert entry["flip_rate"] == 0.0
    assert entry["category"] == OPTIMIZABLE


def test_report_numbers_match_inputs():
    rows = _runs("audit", 0, 3, 4) + _runs("audit", 1, 4, 4)
    report = curate_tasks(rows)
    entry = report["classifications"]["audit"]
    assert entry["per_candidate"][0] == {
        "runs": 4,
        "successes": 3,
        "rate": 0.75,
        "score_variance": 0.0,
    }
    assert entry["per_candidate"][1]["rate"] == 1.0
    assert entry["flip_rate"] == pytest.approx(1 / 8)
    assert entry["repeated_runs"] == 8
    assert entry["flipped_configs"] == 1
    assert entry["max_score_variance"] == 0.0
    assert entry["category"] == OPTIMIZABLE
    assert report["thresholds"] == {
        "easy_rate": 0.8,
        "impossible_rate": 0.05,
        "flaky_flip_rate": 0.2,
        "flaky_score_variance": 0.05,
    }


def test_custom_thresholds_are_respected():
    rows = _runs("custom", 0, 10, 10) + _runs("custom", 1, 5, 10)
    assert classify_tasks(rows)["custom"]["category"] == FLAKY
    thresholds = CurationThresholds(easy_rate=0.5, flaky_flip_rate=0.3)
    assert classify_tasks(rows, thresholds=thresholds)["custom"]["category"] == EASY


def test_invalid_thresholds_fail_fast():
    with pytest.raises(ValueError):
        CurationThresholds(easy_rate=0.0)
    with pytest.raises(ValueError):
        CurationThresholds(easy_rate=1.5)
    with pytest.raises(ValueError):
        CurationThresholds(impossible_rate=-0.1)
    with pytest.raises(ValueError):
        CurationThresholds(easy_rate=0.5, impossible_rate=0.5)
    with pytest.raises(ValueError):
        CurationThresholds(flaky_flip_rate=1.2)
    with pytest.raises(ValueError):
        CurationThresholds(flaky_score_variance=-0.01)


def test_empty_matrix_reports_zero_and_fails_calibration():
    report = curate_tasks([])
    assert report["counts"] == {EASY: 0, OPTIMIZABLE: 0, IMPOSSIBLE: 0, FLAKY: 0}
    assert report["kept_rows"] == []
    combined = curated_calibration([])
    assert combined["passed"] is False


def test_curated_calibration_matches_plain_gates_without_removals():
    rows = _calibration_rows()
    plain = calibration_gates(summarize(rows))
    assert plain["passed"] is True
    combined = curated_calibration(rows)
    assert combined["curation"]["removed_tasks"] == {IMPOSSIBLE: [], FLAKY: []}
    assert combined["gates"] == plain
    assert combined["passed"] == plain["passed"]


def test_curation_does_not_weaken_completeness_gate():
    rows = [
        dict(row, success=False, score=0.0) if row["task"] == "t0" else row
        for row in _calibration_rows()
    ]
    combined = curated_calibration(rows)
    assert combined["curation"]["removed_tasks"][IMPOSSIBLE] == ["t0"]
    kept_rows = combined["curation"]["kept_rows"]
    assert combined["gates"] == calibration_gates(summarize(kept_rows))
    assert combined["gates"]["complete"] is False
    assert combined["passed"] is False
    assert combined["passed"] == combined["gates"]["passed"]


def test_curation_keeps_easy_tasks_so_too_easy_still_fails_gates():
    rows = [dict(row, success=True, score=1.0) for row in _calibration_rows()]
    combined = curated_calibration(rows)
    assert combined["curation"]["counts"][EASY] == 45
    assert combined["curation"]["removed_tasks"] == {IMPOSSIBLE: [], FLAKY: []}
    assert combined["gates"]["best_seed_success_in_range"] is False
    assert combined["passed"] is False


def test_removing_impossible_task_restores_no_gate_relaxation():
    extra = [
        {
            "seed_index": seed_index,
            "task": "t-impossible",
            "split": "dev",
            "category": "extraction",
            "seed": 1701,
            "success": False,
            "score": 0.0,
            "cost": 0.01,
        }
        for seed_index in range(4)
    ]
    rows = _calibration_rows() + extra
    assert calibration_gates(summarize(rows))["complete"] is False
    combined = curated_calibration(rows)
    assert combined["curation"]["removed_tasks"][IMPOSSIBLE] == ["t-impossible"]
    assert combined["curation"]["kept_rows"] == _calibration_rows()
    assert combined["gates"] == calibration_gates(summarize(_calibration_rows()))
    assert combined["passed"] == combined["gates"]["passed"]
