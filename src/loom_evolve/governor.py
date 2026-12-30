"""Hard gates, three-level budgets, and experiment stop conditions."""
from __future__ import annotations

from dataclasses import dataclass, field

from .config import ExperimentConfig


class GateRejected(RuntimeError):
    pass


@dataclass
class Usage:
    task_runs: int = 0
    tokens: int = 0
    cost: float = 0.0
    steps: int = 0
    wall_s: float = 0.0
    tool_calls: int = 0
    proposal_calls: int = 0
    model_calls: int = 0


@dataclass
class Governor:
    config: ExperimentConfig
    experiment: Usage = field(default_factory=Usage)
    candidates: dict[str, Usage] = field(default_factory=dict)
    constitutional_violations: int = 0
    stale_generations: int = 0
    stopped_reason: str | None = None
    # Reservations are deliberately kept separate from committed usage. A run
    # whose journal cannot be persisted remains reserved and cannot be retried.
    reservations: dict[str, tuple[str, Usage]] = field(default_factory=dict, repr=False)
    settlements: dict[str, Usage] = field(default_factory=dict, repr=False)
    settlement_status: dict[str, str] = field(default_factory=dict, repr=False)
    settlement_failures: dict[str, str] = field(default_factory=dict, repr=False)

    def hard_gate(self, *, static_valid: bool = True, policy_violations: int = 0,
                  over_run_budget: bool = False, replay_consistent: bool = True) -> None:
        reasons = []
        if not static_valid: reasons.append("static_validation")
        if policy_violations: reasons.append("policy_violation")
        if over_run_budget: reasons.append("run_budget")
        if not replay_consistent: reasons.append("replay_inconsistent")
        if reasons:
            raise GateRejected(",".join(reasons))

    @staticmethod
    def _add(left: Usage, right: Usage) -> Usage:
        return Usage(**{
            key: getattr(left, key) + getattr(right, key)
            for key in Usage.__dataclass_fields__
        })

    def _reserved_usage(self, candidate_id: str | None = None,
                        *, exclude_reservation_id: str | None = None) -> Usage:
        total = Usage()
        for reservation_id, (owner, usage) in self.reservations.items():
            if reservation_id == exclude_reservation_id:
                continue
            if candidate_id is None or owner == candidate_id:
                total = self._add(total, usage)
        return total

    def _check_run_reservation(self, candidate_id: str, projected: Usage) -> None:
        candidate = self.candidates.get(candidate_id, Usage())
        experiment_reserved = self._reserved_usage()
        candidate_reserved = self._reserved_usage(candidate_id)
        if (self.config.model_call_cap is not None
                and self.experiment.model_calls + experiment_reserved.model_calls + projected.model_calls
                > self.config.model_call_cap):
            self.stopped_reason = "experiment_model_call_budget"
            raise GateRejected(self.stopped_reason)
        if (self.config.candidate_task_run_cap is not None
                and candidate.task_runs + candidate_reserved.task_runs + projected.task_runs
                > self.config.candidate_task_run_cap):
            raise GateRejected("candidate_task_run_budget")
        if (self.config.task_run_cap is not None
                and self.experiment.task_runs + experiment_reserved.task_runs + projected.task_runs
                > self.config.task_run_cap):
            self.stopped_reason = "experiment_task_run_budget"
            raise GateRejected(self.stopped_reason)
        if (self.config.budget_cost_cap is not None
                and self.experiment.cost + experiment_reserved.cost + projected.cost
                > self.config.budget_cost_cap):
            self.stopped_reason = "experiment_cost_budget"
            raise GateRejected(self.stopped_reason)

    def _check_settlement_caps(self, reservation_id: str, candidate_id: str,
                               usage: Usage) -> None:
        """Validate settled usage before replacing its reservation.

        The reservation being settled is excluded from pending usage so the
        actual usage replaces its projection instead of being counted twice.
        Other pending reservations remain part of the fail-closed cap check.
        """
        experiment_reserved = self._reserved_usage(exclude_reservation_id=reservation_id)
        candidate_reserved = self._reserved_usage(
            candidate_id, exclude_reservation_id=reservation_id
        )
        if (self.config.model_call_cap is not None
                and self.experiment.model_calls + experiment_reserved.model_calls + usage.model_calls
                > self.config.model_call_cap):
            self.stopped_reason = "experiment_model_call_budget"
            raise GateRejected(self.stopped_reason)
        candidate = self.candidates.get(candidate_id, Usage())
        if (self.config.candidate_task_run_cap is not None
                and candidate.task_runs + candidate_reserved.task_runs + usage.task_runs
                > self.config.candidate_task_run_cap):
            raise GateRejected("candidate_task_run_budget")
        if (self.config.task_run_cap is not None
                and self.experiment.task_runs + experiment_reserved.task_runs + usage.task_runs
                > self.config.task_run_cap):
            self.stopped_reason = "experiment_task_run_budget"
            raise GateRejected(self.stopped_reason)
        if (self.config.budget_cost_cap is not None
                and self.experiment.cost + experiment_reserved.cost + usage.cost
                > self.config.budget_cost_cap):
            self.stopped_reason = "experiment_cost_budget"
            raise GateRejected(self.stopped_reason)

    def reserve_run(self, candidate_id: str, projected: Usage | None = None, *,
                    reservation_id: str | None = None) -> None:
        projected = projected or Usage(task_runs=1, model_calls=1)
        if reservation_id is not None:
            if reservation_id in self.reservations:
                raise GateRejected("run_already_reserved")
            if reservation_id in self.settlements:
                raise GateRejected("run_already_settled")
        self._check_run_reservation(candidate_id, projected)
        if reservation_id is not None:
            self.reservations[reservation_id] = (candidate_id, Usage(**{
                key: getattr(projected, key) for key in Usage.__dataclass_fields__
            }))

    def _run_budget_error(self, usage: Usage) -> bool:
        budget = self.config.run_budget
        return (usage.task_runs > 1 or usage.steps > budget.max_steps or usage.tokens > budget.max_tokens
                or usage.wall_s > budget.max_wall_s or usage.tool_calls > budget.per_tool
                or (budget.max_cost is not None and usage.cost > budget.max_cost))

    def _commit_run(self, candidate_id: str, usage: Usage) -> None:
        candidate = self.candidates.setdefault(candidate_id, Usage())
        for target in (candidate, self.experiment):
            for key in Usage.__dataclass_fields__:
                setattr(target, key, getattr(target, key) + getattr(usage, key))

    def settle_run(self, reservation_id: str, usage: Usage, *, status: str = "completed") -> Usage:
        previous = self.settlements.get(reservation_id)
        if previous is not None:
            if self.settlement_status.get(reservation_id) == status:
                return previous
            raise GateRejected("run_already_settled")
        reservation = self.reservations.get(reservation_id)
        if reservation is None:
            raise GateRejected("unknown_run_reservation")
        candidate_id, _projected = reservation
        settled = Usage(**{
            key: getattr(usage, key) for key in Usage.__dataclass_fields__
        })
        self._check_settlement_caps(reservation_id, candidate_id, settled)
        self.reservations.pop(reservation_id)
        self._commit_run(candidate_id, settled)
        self.settlements[reservation_id] = settled
        self.settlement_status[reservation_id] = status
        if self._run_budget_error(settled):
            raise GateRejected("run_budget")
        return settled

    def quarantine_run(self, reservation_id: str, reason: str) -> None:
        if reservation_id in self.reservations:
            self.settlement_failures[reservation_id] = reason
            self.stopped_reason = "run_settlement:" + reason

    def record_run(self, candidate_id: str, usage: Usage) -> None:
        if self._run_budget_error(usage):
            raise GateRejected("run_budget")
        self._check_run_reservation(candidate_id, usage)
        self._commit_run(candidate_id, usage)

    def reserve_proposal(self, *, projected_tokens: int = 0, projected_cost: float = 0.0,
                         projected_calls: int = 1) -> None:
        """Gate a proposal before its model client can be called."""
        if projected_tokens < 0 or projected_cost < 0 or projected_calls < 0:
            raise ValueError("projected proposal usage cannot be negative")
        if (self.config.budget_cost_cap is not None
                and self.experiment.cost + projected_cost > self.config.budget_cost_cap):
            self.stopped_reason = "experiment_cost_budget"
            raise GateRejected(self.stopped_reason)
        if (self.config.model_call_cap is not None
                and self.experiment.model_calls + projected_calls > self.config.model_call_cap):
            self.stopped_reason = "experiment_model_call_budget"
            raise GateRejected(self.stopped_reason)

    def record_proposal_cost(self, *, tokens: int, cost: float, calls: int = 1) -> None:
        self.reserve_proposal(projected_tokens=tokens, projected_cost=cost, projected_calls=calls)
        self.experiment.tokens += tokens
        self.experiment.cost += cost
        self.experiment.proposal_calls += calls
        self.experiment.model_calls += calls

    def record_constitutional_violations(self, count: int = 1) -> None:
        self.constitutional_violations += count
        if self.constitutional_violations >= 3:
            self.stopped_reason = "constitutional_violations"

    def record_generation(self, hypervolume_gain: float) -> None:
        self.stale_generations = self.stale_generations + 1 if hypervolume_gain < 0.01 else 0
        if self.stale_generations >= 2:
            self.stopped_reason = "pareto_stagnation"

    def should_stop(self, generation: int) -> bool:
        if self.constitutional_violations >= 3:
            self.stopped_reason = "constitutional_violations"
        if generation >= self.config.generations:
            self.stopped_reason = self.stopped_reason or "generation_limit"
        if (self.config.task_run_cap is not None and self.experiment.task_runs >= self.config.task_run_cap):
            self.stopped_reason = self.stopped_reason or "experiment_task_run_budget"
        if (self.config.budget_cost_cap is not None and self.experiment.cost >= self.config.budget_cost_cap):
            self.stopped_reason = self.stopped_reason or "experiment_cost_budget"
        return self.stopped_reason is not None

    def interrupt(self) -> None:
        self.stopped_reason = "human_interrupt"
