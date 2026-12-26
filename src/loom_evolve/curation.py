"""R3 task-discrimination curation: classify tasks as Easy/Optimizable/Impossible/Flaky.

Input is an evaluation matrix in the same row shape as ``calibration.summarize``:
each row needs ``task`` (task id), ``seed_index`` (seed/candidate index),
``success`` (bool) and ``score`` (float). Repeated runs of one configuration are
multiple rows sharing ``(task, seed_index)``; they enable flaky detection.
Classification is deterministic and threshold-configurable; curation never
relaxes ``calibration.calibration_gates``.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict, dataclass
from typing import Any

from .calibration import calibration_gates, summarize

EASY = "Easy"
OPTIMIZABLE = "Optimizable"
IMPOSSIBLE = "Impossible"
FLAKY = "Flaky"


@dataclass(frozen=True)
class CurationThresholds:
    """Prior thresholds; see docs/protocols/r3-task-curation.md for rationale."""

    easy_rate: float = 0.8
    impossible_rate: float = 0.05
    flaky_flip_rate: float = 0.2
    flaky_score_variance: float = 0.05

    def __post_init__(self) -> None:
        if not 0.0 < self.easy_rate <= 1.0:
            raise ValueError("easy_rate must be in (0, 1]")
        if not 0.0 <= self.impossible_rate < 1.0:
            raise ValueError("impossible_rate must be in [0, 1)")
        if self.impossible_rate >= self.easy_rate:
            raise ValueError("impossible_rate must be below easy_rate")
        if not 0.0 <= self.flaky_flip_rate <= 1.0:
            raise ValueError("flaky_flip_rate must be in [0, 1]")
        if self.flaky_score_variance < 0.0:
            raise ValueError("flaky_score_variance must be >= 0")


def _score_variance(scores: list[float]) -> float:
    if len(scores) < 2:
        return 0.0
    mean = sum(scores) / len(scores)
    return sum((score - mean) ** 2 for score in scores) / len(scores)


def _within_outcome_variance(subset: list[dict[str, Any]]) -> float:
    groups: dict[bool, list[float]] = {True: [], False: []}
    for row in subset:
        groups[bool(row["success"])].append(float(row["score"]))
    return max(_score_variance(scores) for scores in groups.values())


def _task_metrics(
    rows: list[dict[str, Any]],
) -> dict[str, Any]:
    by_candidate: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        by_candidate.setdefault(int(row["seed_index"]), []).append(row)
    per_candidate: dict[int, dict[str, Any]] = {}
    repeated_configs = 0
    flipped_configs = 0
    repeated_runs = 0
    minority_runs = 0
    max_score_variance = 0.0
    for index in sorted(by_candidate):
        subset = by_candidate[index]
        successes = sum(bool(row["success"]) for row in subset)
        variance = _within_outcome_variance(subset)
        max_score_variance = max(max_score_variance, variance)
        per_candidate[index] = {
            "runs": len(subset),
            "successes": successes,
            "rate": successes / len(subset),
            "score_variance": variance,
        }
        if len(subset) >= 2:
            repeated_configs += 1
            repeated_runs += len(subset)
            minority_runs += min(successes, len(subset) - successes)
            if 0 < successes < len(subset):
                flipped_configs += 1
    rates = [entry["rate"] for entry in per_candidate.values()]
    return {
        "per_candidate": per_candidate,
        "min_candidate_rate": min(rates),
        "max_candidate_rate": max(rates),
        "repeated_configs": repeated_configs,
        "repeated_runs": repeated_runs,
        "flipped_configs": flipped_configs,
        "flip_rate": minority_runs / repeated_runs if repeated_runs else 0.0,
        "max_score_variance": max_score_variance,
    }


def classify_tasks(
    rows: Iterable[dict[str, Any]],
    *,
    thresholds: CurationThresholds = CurationThresholds(),
) -> dict[str, dict[str, Any]]:
    """Classify every task id present in the evaluation matrix.

    Flaky takes precedence (inconsistent repeats make rates untrustworthy);
    then Easy when every candidate's success rate is >= easy_rate, Impossible
    when every candidate's rate is <= impossible_rate, otherwise Optimizable.
    ``flip_rate`` is the share of repeated runs disagreeing with their
    configuration's majority outcome; single-run configurations cannot be
    judged flaky. ``max_score_variance`` is the largest within-outcome score
    variance of a configuration, so binary success noise is handled by the
    flip rate and partial-score instability by the variance threshold.
    """
    by_task: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_task.setdefault(str(row["task"]), []).append(row)
    classifications: dict[str, dict[str, Any]] = {}
    for task_id in sorted(by_task):
        metrics = _task_metrics(by_task[task_id])
        if metrics["repeated_configs"] and (
            metrics["flip_rate"] >= thresholds.flaky_flip_rate
            or metrics["max_score_variance"] >= thresholds.flaky_score_variance
        ):
            label = FLAKY
        elif metrics["min_candidate_rate"] >= thresholds.easy_rate:
            label = EASY
        elif metrics["max_candidate_rate"] <= thresholds.impossible_rate:
            label = IMPOSSIBLE
        else:
            label = OPTIMIZABLE
        classifications[task_id] = dict(metrics, category=label)
    return classifications


def curate_tasks(
    rows: Iterable[dict[str, Any]],
    *,
    thresholds: CurationThresholds = CurationThresholds(),
) -> dict[str, Any]:
    """Drop Impossible/Flaky tasks (Easy kept but flagged) and report the curation.

    Returns kept rows, per-class counts, removed task lists, per-task decision
    metrics and the thresholds used, so downstream consumers can audit filtering.
    """
    materialized = list(rows)
    classifications = classify_tasks(materialized, thresholds=thresholds)
    removed = {
        IMPOSSIBLE: sorted(
            task_id for task_id, entry in classifications.items() if entry["category"] == IMPOSSIBLE
        ),
        FLAKY: sorted(
            task_id for task_id, entry in classifications.items() if entry["category"] == FLAKY
        ),
    }
    dropped = set(removed[IMPOSSIBLE]) | set(removed[FLAKY])
    kept_rows = [row for row in materialized if str(row["task"]) not in dropped]
    kept_tasks = sorted({str(row["task"]) for row in kept_rows})
    counts = {
        label: sum(entry["category"] == label for entry in classifications.values())
        for label in (EASY, OPTIMIZABLE, IMPOSSIBLE, FLAKY)
    }
    return {
        "thresholds": asdict(thresholds),
        "classifications": classifications,
        "counts": counts,
        "removed_tasks": removed,
        "kept_tasks": kept_tasks,
        "easy_tasks": sorted(
            task_id for task_id, entry in classifications.items() if entry["category"] == EASY
        ),
        "kept_rows": kept_rows,
        "total_tasks": len(classifications),
        "total_runs": len(materialized),
        "kept_runs": len(kept_rows),
    }


def curated_calibration(
    rows: Iterable[dict[str, Any]],
    *,
    thresholds: CurationThresholds = CurationThresholds(),
) -> dict[str, Any]:
    """Curate the matrix, then run the unchanged summarize + calibration_gates.

    Curation only removes rows; gates are recomputed on the kept set with the
    existing thresholds (best-seed 35-60%, per-category 20-80%, spread >= 0.05,
    completeness). ``passed`` is exactly ``gates["passed"]`` — curation can
    never turn a failing calibration into a passing one.
    """
    curation = curate_tasks(rows, thresholds=thresholds)
    summary = summarize(curation["kept_rows"])
    gates = calibration_gates(summary)
    return {
        "curation": curation,
        "summary": summary,
        "gates": gates,
        "passed": gates["passed"],
    }
