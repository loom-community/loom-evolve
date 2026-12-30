"""Noise- and cost-aware selection for governed scaffold evolution."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from .selector import Fitness


@dataclass(frozen=True)
class SelectionPolicy:
    noise_band: float = 0.017
    beta0: float = 0.1
    beta1: float = 44.5
    score_weight: float = 0.0
    cost_weight: float = 15.0
    novelty_weight: float = 0.5


@dataclass(frozen=True)
class SelectionDecision:
    candidate_id: str
    admissible: bool
    score_delta: float
    cost_delta: float
    novelty: float
    reason: str


def relative_cost_change(candidate: float, incumbent: float) -> float:
    if candidate < 0 or incumbent < 0:
        return float("inf")
    if incumbent == 0:
        return 0.0 if candidate == 0 else float("inf")
    return (candidate - incumbent) / incumbent


def structural_novelty(
    candidate_components: Iterable[str],
    tried_components: Iterable[str],
) -> float:
    candidate = set(candidate_components)
    tried = set(tried_components)
    if not candidate:
        return 0.0
    return len(candidate - tried) / len(candidate)


class RegularizedSelector:
    """Judge candidates without performing promotion or mutating runtime state."""

    def __init__(self, policy: SelectionPolicy | None = None):
        self.policy = policy or SelectionPolicy()

    def judge(
        self,
        incumbent: Fitness,
        candidate: Fitness,
        historical_best: float,
        candidate_components: Iterable[str] = (),
        tried_components: Iterable[str] = (),
    ) -> SelectionDecision:
        score_delta = candidate.mean_score - incumbent.mean_score
        cost_delta = relative_cost_change(candidate.average_cost, incumbent.average_cost)
        novelty = structural_novelty(candidate_components, tried_components)
        if candidate.average_cost < 0 or incumbent.average_cost < 0:
            return SelectionDecision(
                candidate.candidate.candidate_id,
                False,
                score_delta,
                cost_delta,
                novelty,
                "negative cost is rejected",
            )
        if incumbent.average_cost == 0 and candidate.average_cost > 0:
            return SelectionDecision(
                candidate.candidate.candidate_id,
                False,
                score_delta,
                cost_delta,
                novelty,
                "positive cost against zero-cost incumbent is rejected",
            )
        floor = historical_best - self.policy.noise_band
        if candidate.mean_score < floor:
            return SelectionDecision(
                candidate.candidate.candidate_id,
                False,
                score_delta,
                cost_delta,
                novelty,
                f"below historical floor {floor:.4f}",
            )
        if score_delta > self.policy.noise_band:
            allowance = self.policy.beta0 + self.policy.beta1 * score_delta
            admissible = cost_delta <= allowance
            reason = (
                f"score gain {score_delta:+.4f}, cost change {cost_delta:+.4f}, "
                f"allowance {allowance:+.4f}"
            )
        else:
            shaped = (
                self.policy.score_weight * score_delta
                - self.policy.cost_weight * cost_delta
                + self.policy.novelty_weight * novelty
            )
            admissible = shaped > 0
            reason = f"within noise band, shaped utility {shaped:+.4f}"
        return SelectionDecision(
            candidate.candidate.candidate_id,
            admissible,
            score_delta,
            cost_delta,
            novelty,
            reason,
        )

    def select(
        self,
        incumbent: Fitness,
        candidates: Iterable[Fitness],
        historical_best: float,
        components: dict[str, Iterable[str]] | None = None,
        tried_components: Iterable[str] = (),
    ) -> tuple[Fitness | None, tuple[SelectionDecision, ...]]:
        candidates = list(candidates)
        components = components or {}
        decisions = tuple(
            self.judge(
                incumbent,
                candidate,
                historical_best,
                components.get(candidate.candidate.candidate_id, ()),
                tried_components,
            )
            for candidate in candidates
        )
        admissible = [candidate for candidate, decision in zip(candidates, decisions) if decision.admissible]
        winner = max(admissible, key=lambda item: (item.mean_score, -item.average_cost, -item.average_steps), default=None)
        return winner, decisions
