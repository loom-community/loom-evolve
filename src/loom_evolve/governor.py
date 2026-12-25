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

    def hard_gate(self, *, static_valid: bool = True, policy_violations: int = 0,
                  over_run_budget: bool = False, replay_consistent: bool = True) -> None:
        reasons = []
        if not static_valid: reasons.append("static_validation")
        if policy_violations: reasons.append("policy_violation")
        if over_run_budget: reasons.append("run_budget")
        if not replay_consistent: reasons.append("replay_inconsistent")
        if reasons:
            raise GateRejected(",".join(reasons))

    def reserve_run(self, candidate_id: str, projected: Usage | None = None) -> None:
        projected = projected or Usage(task_runs=1, model_calls=1)
        candidate = self.candidates.setdefault(candidate_id, Usage())
        if (self.config.model_call_cap is not None
                and self.experiment.model_calls + projected.model_calls > self.config.model_call_cap):
            self.stopped_reason = "experiment_model_call_budget"
            raise GateRejected(self.stopped_reason)
        if (self.config.candidate_task_run_cap is not None
                and candidate.task_runs + projected.task_runs > self.config.candidate_task_run_cap):
            raise GateRejected("candidate_task_run_budget")
        if (self.config.task_run_cap is not None
                and self.experiment.task_runs + projected.task_runs > self.config.task_run_cap):
            self.stopped_reason = "experiment_task_run_budget"
            raise GateRejected(self.stopped_reason)
        if (self.config.budget_cost_cap is not None
                and self.experiment.cost + projected.cost > self.config.budget_cost_cap):
            self.stopped_reason = "experiment_cost_budget"
            raise GateRejected(self.stopped_reason)

    def record_run(self, candidate_id: str, usage: Usage) -> None:
        budget = self.config.run_budget
        if (usage.task_runs > 1 or usage.steps > budget.max_steps or usage.tokens > budget.max_tokens
                or usage.wall_s > budget.max_wall_s or usage.tool_calls > budget.per_tool
                or (budget.max_cost is not None and usage.cost > budget.max_cost)):
            raise GateRejected("run_budget")
        self.reserve_run(candidate_id, usage)
        candidate = self.candidates.setdefault(candidate_id, Usage())
        for target in (candidate, self.experiment):
            for key in Usage.__dataclass_fields__:
                setattr(target, key, getattr(target, key) + getattr(usage, key))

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
