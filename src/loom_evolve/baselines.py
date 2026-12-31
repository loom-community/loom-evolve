"""Budget-matched baseline arms for defensible evolution claims (roadmap R2).

Every arm reuses the evolution arm's accounting path: Governor reservation and
recording inside ``CascadeEvaluator._run``, archive evaluation rows tagged with
an ``arm`` label, and ``GovernedBoundary`` submission when the evaluator has a
boundary attached. The arm label isolates repeated evaluations of the same
content-addressed candidate (a placebo copy collapses to the parent's id).
"""
from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import Any

from .archive import Archive
from .evaluator import CascadeEvaluator, EvaluationTask
from .experiment_stats import cluster_sensitivity, paired_bootstrap
from .genotype import Candidate, SetPrompt, apply_patch
from .governor import GateRejected, Usage
from .proposer import propose_random
from .selector import Fitness


@dataclass(frozen=True)
class RunResult:
    task_id: str
    seed: int
    success: bool
    score: float


@dataclass(frozen=True)
class ArmSummary:
    arm: str
    candidate: Candidate
    fitness: Fitness
    usage: Usage
    results: tuple[RunResult, ...]

    @property
    def scores(self) -> tuple[float, ...]:
        return tuple(item.score for item in self.results)


class _ArmArchive:
    """Delegate to the real archive while tagging evaluation rows with an arm."""

    def __init__(self, archive: Archive, arm: str):
        self._archive = archive
        self._arm = arm

    def __getattr__(self, name: str) -> Any:
        return getattr(self._archive, name)

    def record_evaluation(self, candidate_id: str, **kwargs: Any) -> None:
        self._archive.record_evaluation(candidate_id, arm=self._arm, **kwargs)

    def evaluation(self, candidate_id: str, **kwargs: Any) -> dict[str, Any] | None:
        return self._archive.evaluation(candidate_id, arm=self._arm, **kwargs)


@contextmanager
def _arm_scope(evaluator: CascadeEvaluator, arm: str) -> Iterator[None]:
    original = evaluator.archive
    evaluator.archive = _ArmArchive(original, arm)
    try:
        yield
    finally:
        evaluator.archive = original


def _usage_delta(before: Usage, after: Usage) -> Usage:
    return Usage(**{name: getattr(after, name) - getattr(before, name)
                    for name in Usage.__dataclass_fields__})


def _usage_total(usages: Sequence[Usage]) -> Usage:
    return Usage(**{name: sum(getattr(usage, name) for usage in usages)
                    for name in Usage.__dataclass_fields__})


def _evaluation_watermark(archive: Archive) -> int:
    return max((row["id"] for row in archive.rows("evaluations")), default=0)


def evaluate_arm(evaluator: CascadeEvaluator, candidate: Candidate, *, arm: str,
                 tasks: Sequence[EvaluationTask], seeds: Sequence[int],
                 budget_phase: str = "dev") -> ArmSummary:
    """Validate, submit, and evaluate one candidate under an isolated arm label.

    Validation routes through the attached GovernedBoundary when present;
    budget reservation and run recording happen inside the shared evaluator.
    """
    archive = evaluator.archive
    experiment_id = evaluator.governor.config.experiment_id
    if not archive.exists(candidate.candidate_id):
        archive.record_candidate(experiment_id, candidate)
    evaluator.validate(candidate)
    before = Usage(**evaluator.governor.experiment.__dict__)
    watermark = _evaluation_watermark(archive)
    with _arm_scope(evaluator, arm):
        fitness = evaluator._run(candidate, list(tasks), list(seeds), budget_phase=budget_phase)
    if evaluator.resume:
        rows = [
            archive.evaluation(candidate.candidate_id, arm=arm, split=task.split,
                               task_id=task.id, seed=seed)
            for task in tasks for seed in seeds
        ]
        rows = [row for row in rows if row is not None]
    else:
        rows = [row for row in archive.rows("evaluations")
                if row["id"] > watermark and row["arm"] == arm
                and row["candidate_id"] == candidate.candidate_id]
    results = tuple(RunResult(row["task_id"], row["seed"], bool(row["success"]), row["score"])
                    for row in rows)
    usage = _usage_delta(before, evaluator.governor.experiment)
    archive.record_status(experiment_id, candidate, "evaluated")
    return ArmSummary(arm, candidate, fitness, usage, results)


def run_placebo(evaluator: CascadeEvaluator, parent: Candidate, *,
                tasks: Sequence[EvaluationTask], seeds: Sequence[int],
                arm: str = "placebo", budget_phase: str = "dev") -> ArmSummary:
    """Re-evaluate a structural copy of the parent.

    The content hash collapses the copy to the parent's candidate_id, so the
    arm label (not a new id) isolates the placebo rows from the parent's rows.
    """
    child = Candidate(parent.spec, dict(parent.harness), parent_ids=(parent.candidate_id,),
                      proposer="placebo", rationale="parent copy without structural change")
    return evaluate_arm(evaluator, child, arm=arm, tasks=tasks, seeds=seeds,
                        budget_phase=budget_phase)


def run_best_of_n(evaluator: CascadeEvaluator, candidate: Candidate, *, retries: int,
                  tasks: Sequence[EvaluationTask], seed: int, arm: str = "best_of_n",
                  budget_phase: str = "dev") -> tuple[ArmSummary, list[ArmSummary]]:
    """Repeat the seed candidate N times on fresh seeds and keep the best run.

    Every retry is fully ledgered; selection happens only after all N runs.
    The returned best summary keeps the winning retry's fitness and results,
    but its usage aggregates all retries so cost comparisons stay honest.
    """
    if retries < 1:
        raise ValueError("retries must be positive")
    summaries = [
        evaluate_arm(evaluator, candidate, arm=f"{arm}:retry{index}", tasks=tasks,
                     seeds=[seed + index], budget_phase=budget_phase)
        for index in range(retries)
    ]
    best = max(summaries, key=lambda item: (item.fitness.mean_score, item.fitness.success_rate,
                                            -item.fitness.average_cost))
    total = _usage_total([summary.usage for summary in summaries])
    return replace(best, usage=total), summaries


def run_majority_vote(evaluator: CascadeEvaluator, candidate: Candidate, *, retries: int,
                      tasks: Sequence[EvaluationTask], seed: int, arm: str = "majority_vote",
                      budget_phase: str = "dev") -> ArmSummary:
    """Repeat the seed candidate N times; a task succeeds on strict majority.

    The voted score per task is the mean score across retries. The reported
    usage and per-decision cost include every retry, keeping the arm honest
    about its full compute.
    """
    if retries < 1:
        raise ValueError("retries must be positive")
    summaries = [
        evaluate_arm(evaluator, candidate, arm=f"{arm}:retry{index}", tasks=tasks,
                     seeds=[seed + index], budget_phase=budget_phase)
        for index in range(retries)
    ]
    voted: list[RunResult] = []
    for task in tasks:
        runs = [item for summary in summaries for item in summary.results
                if item.task_id == task.id]
        successes = sum(int(item.success) for item in runs)
        voted.append(RunResult(task.id, seed, successes * 2 > len(runs),
                               sum(item.score for item in runs) / len(runs)))
    usage = _usage_total([summary.usage for summary in summaries])
    decisions = len(voted)
    fitness = Fitness(candidate,
                      sum(item.score for item in voted) / decisions,
                      usage.cost / decisions,
                      usage.steps / decisions,
                      sum(int(item.success) for item in voted) / decisions)
    return ArmSummary(arm, candidate, fitness, usage, tuple(voted))


def run_iid_random(evaluator: CascadeEvaluator, seed_candidate: Candidate, *, samples: int,
                   tasks: Sequence[EvaluationTask], seeds: Sequence[int], rng_seed: int,
                   arm: str = "iid_random", budget_phase: str = "dev") -> list[ArmSummary]:
    """IID random proposals from the fixed seed, with no fitness-based selection.

    Every sample mutates the original seed (never an evaluated child), so the
    arm measures undirected sampling at matched evaluation cost. Proposal
    generation is local and adds no model calls.
    """
    summaries: list[ArmSummary] = []
    for index in range(samples):
        proposal = propose_random(seed_candidate, seed=rng_seed + index, generation=1)
        candidate = proposal.candidate
        if candidate is None:
            continue
        try:
            summaries.append(evaluate_arm(evaluator, candidate, arm=arm, tasks=tasks,
                                          seeds=seeds, budget_phase=budget_phase))
        except GateRejected as exc:
            status = "rejected_static" if "static_validation" in str(exc) else "eliminated"
            evaluator.archive.record_status(evaluator.governor.config.experiment_id,
                                            candidate, status)
            if evaluator.governor.stopped_reason is not None:
                break
    return summaries


def run_single_step(evaluator: CascadeEvaluator, parent: Candidate, *,
                    tasks: Sequence[EvaluationTask], seeds: Sequence[int], text: str,
                    node_id: str | None = None, arm: str = "single_step",
                    budget_phase: str = "dev") -> ArmSummary:
    """One fixed textbook edit: a single prompt replacement, no model proposal."""
    target = node_id or next((node.id for node in parent.spec.nodes
                              if node.type in {"llm", "agent"}), None)
    if target is None:
        raise ValueError("seed has no llm/agent node to edit")
    operation = SetPrompt(node_id=target, text=text)
    spec, harness = apply_patch(parent.spec, parent.harness, [operation])
    candidate = Candidate(spec, harness, parent_ids=(parent.candidate_id,), patch=(operation,),
                          proposer="single-step", rationale="one fixed prompt edit", generation=1)
    return evaluate_arm(evaluator, candidate, arm=arm, tasks=tasks, seeds=seeds,
                        budget_phase=budget_phase)


def compare_arms(reference: ArmSummary, others: Sequence[ArmSummary], *,
                 iterations: int = 10000, seed: int = 2026,
                 clusters: Mapping[str, str] | None = None) -> dict[str, dict[str, Any]]:
    """Equal-cost comparison table of each arm against the reference arm.

    Paired bootstrap requires identical per-run sample counts; unpaired arms
    get ``paired_bootstrap=None`` and must not be used for superiority claims.
    ``clusters`` maps task_id to task category and adds the R2 task-cluster
    sensitivity analysis; without it ``cluster_sensitivity`` stays ``None``.
    """
    def entry(summary: ArmSummary) -> dict[str, Any]:
        return {
            "candidate_id": summary.candidate.candidate_id,
            "task_runs": summary.usage.task_runs,
            "model_calls": summary.usage.model_calls,
            "cost": summary.usage.cost,
            "mean_score": summary.fitness.mean_score,
            "success_rate": summary.fitness.success_rate,
            "budget_matched": summary.usage.task_runs == reference.usage.task_runs,
        }

    table: dict[str, dict[str, Any]] = {reference.arm: entry(reference)}
    for summary in others:
        item = entry(summary)
        if reference.scores and len(reference.scores) == len(summary.scores):
            item["paired_bootstrap"] = paired_bootstrap(reference.scores, summary.scores,
                                                        iterations=iterations, seed=seed)
            item["cluster_sensitivity"] = None
            if clusters is not None:
                labels = [clusters.get(result.task_id) for result in reference.results]
                if None in labels:
                    raise ValueError("cluster labels missing for reference tasks")
                item["cluster_sensitivity"] = cluster_sensitivity(
                    reference.scores, summary.scores, labels, iterations=iterations, seed=seed)
        else:
            item["paired_bootstrap"] = None
            item["cluster_sensitivity"] = None
        table[summary.arm] = item
    return table
