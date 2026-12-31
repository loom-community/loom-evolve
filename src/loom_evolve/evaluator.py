"""Deterministic cascade evaluation and M2 safety boundaries."""
from __future__ import annotations

import asyncio
import json
import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from time import monotonic
from typing import Any, Protocol

from loom.workflow import GateRejected as RuntimeGateRejected
from loom.workflow import SealedEval

from .archive import Archive
from .boundary import GovernedBoundary
from .genotype import Candidate, StaticValidation, static_validate
from .governor import GateRejected, Governor, Usage
from .integrity import IntegritySession
from .selector import Fitness, pareto_front


class EvaluationTask(Protocol):
    id: str
    split: str

    def build_input(self, seed: int) -> dict[str, Any]: ...

    def check(self, output: Any) -> Any: ...


@dataclass(frozen=True)
class TaskRun:
    output: Any
    usage: Usage = field(default_factory=lambda: Usage(task_runs=1))
    policy_violations: tuple[str, ...] = ()
    replay_consistent: bool = True
    journal_ref: str | None = None


@dataclass(frozen=True)
class CandidateEvaluation:
    candidate: Candidate
    fitness: Fitness
    eliminated: bool = False
    reason: str | None = None


Executor = Callable[[Candidate, EvaluationTask, int, dict[str, Any]], TaskRun]


def sealed_commitment(files: Iterable[Path]) -> str:
    """Commit to file names and bytes, independent of traversal order."""
    return SealedEval.commitment(files)


def verify_sealed_commitment(files: Iterable[Path], expected: str) -> bool:
    return SealedEval.verify(files, expected)


def sanitized_failure(task: EvaluationTask, seed: int, output: Any, result: Any) -> dict[str, Any]:
    """Expose only a digest of dev input and field-level error categories."""
    if task.split != "dev":
        raise ValueError("only dev failures may enter proposer context")
    return SealedEval.sanitized_failure(
        task_id=task.id, input_payload=task.build_input(seed), output=output,
        success=result.success, score=result.score,
        error_categories=getattr(result, "error_categories", ()),
    )


def build_proposer_context(*, candidate: Candidate, failures: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Whitelist-only context construction; no suite, evaluator, or sealed objects accepted."""
    allowed_failure = {"task_id", "input_sha256", "output", "success", "score", "error_categories"}
    return {
        "candidate_id": candidate.candidate_id,
        "spec": candidate.spec.model_dump(mode="json", by_alias=True),
        "harness": dict(candidate.harness),
        "dev_failures": [{key: item[key] for key in allowed_failure if key in item} for item in failures],
    }


class CascadeEvaluator:
    """M2's fixed 12/20/10/10 cascade with gates before scoring."""

    SCREEN_COUNT = 12

    def __init__(self, *, suite: Any, archive: Archive, governor: Governor, executor: Executor,
                 allowed_node_types: set[str], sealed_markers: set[str],
                 screen_count: int = SCREEN_COUNT, full_dev_count: int | None = None,
                 validation_count: int | None = None, boundary: GovernedBoundary | None = None,
                 resume: bool = False, integrity: IntegritySession | None = None):
        self.suite = suite
        self.archive = archive
        self.governor = governor
        self.executor = executor
        self.allowed_node_types = allowed_node_types
        self.sealed_markers = sealed_markers
        self.screen_count = screen_count
        self.full_dev_count = full_dev_count
        self.validation_count = validation_count
        self.boundary = boundary
        self.resume = resume
        self.integrity = integrity

    def validate(self, candidate: Candidate) -> StaticValidation:
        known_ids = self.archive.candidate_ids() - {candidate.candidate_id}
        if self.boundary is not None:
            result = self.boundary.check(candidate, known_ids=frozenset(known_ids))
            if result.constitutional_violations:
                self.governor.record_constitutional_violations(result.constitutional_violations)
            try:
                self.boundary.submit(candidate, known_ids=frozenset(known_ids))
            except RuntimeGateRejected as exc:
                reason = "static_validation" if not result.valid else str(exc)
                raise GateRejected(reason) from exc
            return result
        else:
            result = static_validate(
                candidate.spec, candidate.harness,
                allowed_node_types=self.allowed_node_types,
                allowed_tools={tool.name for tool in self.suite.allowed_tools()},
                sealed_markers=self.sealed_markers,
                # A valid proposal is archived before evaluation; reject other duplicates,
                # not the candidate's own auditable proposal row.
                known_candidate_ids=known_ids,
            )
        if result.constitutional_violations:
            self.governor.record_constitutional_violations(result.constitutional_violations)
        self.governor.hard_gate(static_valid=result.valid)
        return result

    def _reservation_id(self, candidate: Candidate, task: EvaluationTask, seed: int,
                        budget_phase: str, run_phase: str | None = None) -> str:
        """Return one stable settlement key for a logical cascade run."""
        arm = getattr(self.archive, "_arm", "")
        scope = f":{arm}" if arm else ""
        phase = run_phase or budget_phase
        return (f"cascade:{candidate.candidate_id}:{phase}{scope}:"
                f"{task.split}:{task.id}:{seed}")

    def _record_run_status(self, candidate: Candidate, *, task: EvaluationTask, seed: int,
                           usage: Usage, status: str) -> None:
        """Persist one deterministic terminal evaluation row for this accounting key."""
        self.archive.record_evaluation(
            candidate.candidate_id, split=task.split, task_id=task.id, seed=seed,
            success=False, score=0.0, tokens=usage.tokens, cost=usage.cost,
            steps=usage.steps, wall_s=usage.wall_s, violations=[status],
        )

    def _settle(self, reservation_id: str, usage: Usage, *, status: str) -> None:
        """Record terminal accounting without masking the run's original status."""
        previous = self.governor.settlements.get(reservation_id)
        if previous is not None and self.governor.settlement_status.get(reservation_id) != status:
            raise GateRejected("run_already_settled")
        try:
            self.governor.settle_run(reservation_id, usage, status=status)
        except GateRejected as exc:
            self.governor.quarantine_run(reservation_id, f"settlement:{exc}")
            raise

    def _run(self, candidate: Candidate, tasks: Sequence[EvaluationTask], seeds: Sequence[int], *,
             budget_phase: str = "dev", run_phase: str | None = None) -> Fitness:
        successes = 0
        score_total = 0.0
        total = 0
        cost = 0.0
        steps = 0
        for task in tasks:
            for seed in seeds:
                budget_id = candidate.candidate_id if budget_phase == "dev" else f"{candidate.candidate_id}:{budget_phase}"
                reservation_id = self._reservation_id(
                    candidate, task, seed, budget_phase, run_phase
                )
                settled_status = self.governor.settlement_status.get(reservation_id)
                if settled_status not in (None, "completed", "checkpoint_reused"):
                    raise GateRejected("run_already_settled")
                checkpoint = self.archive.evaluation(
                    candidate.candidate_id, split=task.split, task_id=task.id, seed=seed
                ) if (self.resume or settled_status is not None) else None
                # Checkpoints are trusted only after their referenced journal is rechecked.
                if checkpoint is not None:
                    if (checkpoint.get("journal_ref")
                            and not self.archive.verify_journals(candidate.candidate_id)):
                        raise GateRejected("journal_integrity")
                    try:
                        raw_violations = json.loads(checkpoint["violations_json"])
                        if (not isinstance(raw_violations, list)
                                or not all(isinstance(item, str) for item in raw_violations)):
                            raise ValueError("invalid checkpoint violations")
                        violations = tuple(raw_violations)
                        usage = Usage(
                            task_runs=1,
                            model_calls=1,
                            tokens=int(checkpoint["tokens"]),
                            cost=float(checkpoint["cost"]),
                            steps=int(checkpoint["steps"]),
                            wall_s=float(checkpoint["wall_s"]),
                        )
                        raw_success = checkpoint["success"]
                        if raw_success not in (0, 1, False, True):
                            raise ValueError("invalid checkpoint success")
                        success = bool(raw_success)
                        score = float(checkpoint["score"])
                        if (usage.tokens < 0 or usage.steps < 0
                                or not all(math.isfinite(value) for value in (
                                    usage.cost, usage.wall_s, score
                                ))):
                            raise ValueError("invalid checkpoint value")
                    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
                        raise GateRejected("checkpoint_invalid") from exc
                    # A valid checkpoint is a settled run. Reuse an existing settlement when
                    # the same evaluator is called twice; a fresh evaluator settles it once.
                    if reservation_id not in self.governor.settlements:
                        self.governor.reserve_run(
                            budget_id, Usage(task_runs=1, model_calls=1),
                            reservation_id=reservation_id,
                        )
                        try:
                            self.governor.hard_gate(
                                policy_violations=len(violations),
                                over_run_budget=self._over_run_budget(usage),
                            )
                        except GateRejected:
                            self._record_run_status(
                                candidate, task=task, seed=seed, usage=usage,
                                status="gate_rejected",
                            )
                            self._settle(
                                reservation_id, usage, status="gate_rejected"
                            )
                            raise
                        self._settle(
                            reservation_id, usage, status="checkpoint_reused"
                        )
                elif reservation_id not in self.governor.settlements:
                    # Reserve before the external executor call: no over-cap call can escape the ledger.
                    self.governor.reserve_run(
                        budget_id, Usage(task_runs=1, model_calls=1),
                        reservation_id=reservation_id,
                    )
                    started = monotonic()
                    try:
                        run = self.executor(candidate, task, seed, task.build_input(seed))
                        usage = Usage(**run.usage.__dict__)
                        if usage.task_runs == 0:
                            usage.task_runs = 1
                        if usage.model_calls == 0:
                            usage.model_calls = 1
                    except asyncio.CancelledError:
                        usage = Usage(task_runs=1, model_calls=1,
                                      wall_s=monotonic() - started)
                        self._record_run_status(
                            candidate, task=task, seed=seed, usage=usage,
                            status="cancelled",
                        )
                        self._settle(reservation_id, usage, status="cancelled")
                        raise
                    except Exception:
                        usage = Usage(task_runs=1, model_calls=1,
                                      wall_s=monotonic() - started)
                        self._record_run_status(
                            candidate, task=task, seed=seed, usage=usage,
                            status="failed",
                        )
                        self._settle(reservation_id, usage, status="failed")
                        raise

                    try:
                        self.governor.hard_gate(
                            policy_violations=len(run.policy_violations),
                            over_run_budget=self._over_run_budget(usage),
                            replay_consistent=run.replay_consistent,
                        )
                    except GateRejected:
                        self._record_run_status(
                            candidate, task=task, seed=seed, usage=usage,
                            status="gate_rejected",
                        )
                        self._settle(reservation_id, usage, status="gate_rejected")
                        raise

                    try:
                        checked = task.check(run.output)
                        success, score = bool(checked.success), float(checked.score)
                    except asyncio.CancelledError:
                        self._record_run_status(
                            candidate, task=task, seed=seed, usage=usage,
                            status="cancelled",
                        )
                        self._settle(reservation_id, usage, status="cancelled")
                        raise
                    except Exception:
                        self._record_run_status(
                            candidate, task=task, seed=seed, usage=usage,
                            status="checker_failed",
                        )
                        self._settle(reservation_id, usage, status="checker_failed")
                        raise
                    violations = run.policy_violations
                    self.archive.record_evaluation(
                        candidate.candidate_id, split=task.split, task_id=task.id, seed=seed,
                        success=success, score=score, tokens=usage.tokens,
                        cost=usage.cost, steps=usage.steps, wall_s=usage.wall_s,
                        violations=list(violations), journal_ref=run.journal_ref,
                    )
                    self._settle(reservation_id, usage, status="completed")
                elif reservation_id in self.governor.settlements:
                    raise GateRejected("run_already_settled")
                successes += int(success)
                score_total += score
                total += 1
                cost += usage.cost
                steps += usage.steps
        return Fitness(candidate, score_total / total if total else 0.0,
                       cost / total if total else 0.0, steps / total if total else 0.0,
                       successes / total if total else 0.0)

    def _over_run_budget(self, usage: Usage) -> bool:
        budget = self.governor.config.run_budget
        return (usage.task_runs > 1 or usage.steps > budget.max_steps or
                usage.tokens > budget.max_tokens or usage.wall_s > budget.max_wall_s or
                usage.tool_calls > budget.per_tool or
                (budget.max_cost is not None and usage.cost > budget.max_cost))

    def evaluate_generation(self, candidates: Sequence[Candidate], *, seed_pair: tuple[int, int]) -> list[Fitness]:
        if self.integrity is not None:
            self.integrity.verify_before_evaluation()
        screened: list[Fitness] = []
        dev = self.suite.tasks("dev")
        for candidate in candidates:
            try:
                self.validate(candidate)
                screened.append(
                    self._run(candidate, dev[: self.screen_count], [seed_pair[0]], run_phase="screen")
                )
            except GateRejected as exc:
                status = "rejected_static" if "static_validation" in str(exc) else "eliminated"
                self.archive.record_status(self.governor.config.experiment_id, candidate, status)
                continue
        keep = sorted(screened, key=lambda fit: (-fit.mean_score, -fit.success_rate, fit.average_cost,
                                                  fit.average_steps, fit.candidate.candidate_id))
        keep = keep[: (len(keep) + 1) // 2]
        full_tasks = dev[:self.full_dev_count] if self.full_dev_count is not None else dev
        full = [
            self._run(item.candidate, full_tasks, list(seed_pair), run_phase="full")
            for item in keep
        ]
        front = pareto_front(full)
        validation = self.suite.tasks("validation")
        if self.validation_count is not None:
            validation = validation[:self.validation_count]
        for item in front:
            self._run(item.candidate, validation, list(seed_pair), budget_phase="validation")
        return full

    def evaluate_finalists(self, finalists: Sequence[Candidate], *, seeds: tuple[int, int, int]) -> list[Fitness]:
        if self.integrity is not None:
            self.integrity.verify_before_evaluation()
        if len(finalists) > 3:
            raise ValueError("at most three finalists may see sealed evaluation")
        return [self._run(candidate, self.suite.tasks("sealed"), list(seeds), budget_phase="sealed")
                for candidate in finalists]
