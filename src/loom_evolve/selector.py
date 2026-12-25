"""Multi-objective selection with genotype novelty tie-breaking."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from difflib import SequenceMatcher

from loom.workflow import canonical_json

from .genotype import Candidate


@dataclass(frozen=True)
class Fitness:
    candidate: Candidate
    mean_score: float
    average_cost: float
    average_steps: float
    success_rate: float = 0.0

    @property
    def objectives(self) -> tuple[float, float, float]:
        return self.mean_score, self.average_cost, self.average_steps


def dominates(left: Fitness, right: Fitness) -> bool:
    return (
        left.mean_score >= right.mean_score
        and left.average_cost <= right.average_cost
        and left.average_steps <= right.average_steps
        and left.objectives != right.objectives
    )


def pareto_front(population: Iterable[Fitness]) -> list[Fitness]:
    values = list(population)
    return [item for item in values if not any(dominates(other, item) for other in values if other is not item)]


def novelty(candidate: Candidate, references: Iterable[Candidate]) -> float:
    payload = canonical_json(candidate.spec).decode() + repr(sorted(candidate.harness.items()))
    distances = [
        1.0 - SequenceMatcher(None, payload,
                              canonical_json(ref.spec).decode() + repr(sorted(ref.harness.items()))).ratio()
        for ref in references if ref.candidate_id != candidate.candidate_id
    ]
    return min(distances) if distances else 1.0


def select_parents(population: Iterable[Fitness], count: int) -> list[Fitness]:
    front = pareto_front(population)
    selected: list[Fitness] = []
    remaining = list(front)
    while remaining and len(selected) < count:
        chosen = max(
            remaining,
            key=lambda item: (
                novelty(item.candidate, [x.candidate for x in selected]),
                item.mean_score, item.success_rate, -item.average_cost, -item.average_steps, item.candidate.candidate_id,
            ),
        )
        selected.append(chosen)
        remaining.remove(chosen)
    return selected


def next_generation(seeds: Iterable[Fitness], candidates: Iterable[Fitness], size: int) -> list[Fitness]:
    """Preserve seeds, then fill by Pareto layers and novelty."""
    preserved = list(seeds)
    pool = [x for x in candidates if x.candidate.candidate_id not in {s.candidate.candidate_id for s in preserved}]
    result = preserved[:size]
    while pool and len(result) < size:
        layer = pareto_front(pool)
        ordered = sorted(layer, key=lambda x: novelty(x.candidate, [r.candidate for r in result]), reverse=True)
        result.extend(ordered[: size - len(result)])
        layer_ids = {x.candidate.candidate_id for x in layer}
        pool = [x for x in pool if x.candidate.candidate_id not in layer_ids]
    return result
