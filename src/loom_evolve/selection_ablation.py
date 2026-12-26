"""Matched selection strategies for the R5 selection ablation.

The module is deliberately independent from the experiment loop.  It accepts
already evaluated candidates, so every arm can consume the same immutable pool
and budget snapshot.
"""
from __future__ import annotations

import hashlib
import json
import random
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol, TypeVar

T = TypeVar("T")
StrategyName = Literal["greedy", "random", "map_elites", "island"]


class CandidateId(Protocol):
    @property
    def candidate_id(self) -> str: ...


def _default_id(candidate: Any) -> str:
    value = getattr(candidate, "candidate_id", None)
    if value is not None:
        return str(value)
    if isinstance(candidate, Mapping) and "candidate_id" in candidate:
        return str(candidate["candidate_id"])
    return hashlib.sha256(_canonical(candidate).encode()).hexdigest()


def _canonical(value: Any) -> str:
    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="json")
    elif hasattr(value, "__dict__"):
        value = vars(value)
    return json.dumps(value, sort_keys=True, default=repr, separators=(",", ":"))


@dataclass(frozen=True)
class SelectionConfig:
    """All inputs that must remain matched across ablation arms."""

    count: int
    seed: int = 0
    budget: Mapping[str, int | float | None] = ()
    candidate_pool: tuple[Any, ...] = ()
    score: Callable[[Any], float] = lambda candidate: float(getattr(candidate, "mean_score", 0.0))
    candidate_id: Callable[[Any], str] = _default_id
    descriptor: Callable[[Any], Any] = lambda candidate: getattr(candidate, "descriptor", "default")
    island: Callable[[Any], Any] = lambda candidate: getattr(candidate, "island", "default")

    def __post_init__(self) -> None:
        if self.count < 1:
            raise ValueError("count must be positive")
        if not isinstance(self.budget, Mapping):
            object.__setattr__(self, "budget", dict(self.budget))
        object.__setattr__(self, "candidate_pool", tuple(self.candidate_pool))

    @property
    def pool_fingerprint(self) -> str:
        payload = [_canonical(item) for item in self.candidate_pool]
        return hashlib.sha256("\n".join(payload).encode()).hexdigest()

    @property
    def budget_snapshot(self) -> dict[str, int | float | None]:
        return dict(self.budget)


@dataclass(frozen=True)
class SelectionArmResult:
    arm: str
    strategy: StrategyName
    selected: tuple[Any, ...]
    selected_ids: tuple[str, ...]
    seed: int
    budget: dict[str, int | float | None]
    candidate_pool_fingerprint: str
    component_switches: dict[str, bool]


@dataclass(frozen=True)
class MatchedAblationResult:
    arms: tuple[SelectionArmResult, ...]
    matched: dict[str, Any]

    def by_arm(self) -> dict[str, SelectionArmResult]:
        return {arm.arm: arm for arm in self.arms}


def _ordered(items: Iterable[T], config: SelectionConfig) -> list[T]:
    return sorted(items, key=lambda item: (-config.score(item), config.candidate_id(item)))


def _select(strategy: StrategyName, config: SelectionConfig) -> list[Any]:
    pool = list(config.candidate_pool)
    if config.count > len(pool):
        raise ValueError("count cannot exceed candidate pool size")
    if strategy == "greedy":
        return _ordered(pool, config)[: config.count]
    rng = random.Random(config.seed)
    if strategy == "random":
        rng.shuffle(pool)
        return pool[: config.count]

    groups: dict[Any, list[Any]] = {}
    group_key = config.descriptor if strategy == "map_elites" else config.island
    for candidate in pool:
        groups.setdefault(group_key(candidate), []).append(candidate)
    representatives = [_ordered(group, config)[0] for group in groups.values()]
    representatives.sort(key=lambda item: config.candidate_id(item))
    rng.shuffle(representatives)
    selected = representatives[: config.count]
    if len(selected) < config.count:
        selected_ids = {config.candidate_id(item) for item in selected}
        remainder = [item for item in _ordered(pool, config) if config.candidate_id(item) not in selected_ids]
        selected.extend(remainder[: config.count - len(selected)])
    return selected


def select(strategy: StrategyName, config: SelectionConfig) -> SelectionArmResult:
    """Select one arm from the exact pool and matched configuration."""
    selected = tuple(_select(strategy, config))
    switches = {
        "selection_pressure": strategy != "random",
        "archive_or_diversity": strategy in {"map_elites", "island"},
    }
    return SelectionArmResult(
        arm=strategy,
        strategy=strategy,
        selected=selected,
        selected_ids=tuple(config.candidate_id(item) for item in selected),
        seed=config.seed,
        budget=config.budget_snapshot,
        candidate_pool_fingerprint=config.pool_fingerprint,
        component_switches=switches,
    )


def matched_ablation(
    candidate_pool: Sequence[Any],
    *,
    count: int,
    seed: int = 0,
    budget: Mapping[str, int | float | None] | None = None,
    strategies: Sequence[StrategyName] = ("greedy", "random", "map_elites", "island"),
    score: Callable[[Any], float] | None = None,
    candidate_id: Callable[[Any], str] = _default_id,
    descriptor: Callable[[Any], Any] | None = None,
    island: Callable[[Any], Any] | None = None,
) -> MatchedAblationResult:
    """Run strategy arms with the same pool, budget, seed, and selection size."""
    config = SelectionConfig(
        count=count,
        seed=seed,
        budget=budget or {},
        candidate_pool=tuple(candidate_pool),
        score=score or SelectionConfig.__dataclass_fields__["score"].default,
        candidate_id=candidate_id,
        descriptor=descriptor or SelectionConfig.__dataclass_fields__["descriptor"].default,
        island=island or SelectionConfig.__dataclass_fields__["island"].default,
    )
    if not strategies:
        raise ValueError("at least one strategy is required")
    if len(set(strategies)) != len(strategies):
        raise ValueError("strategies must be unique")
    arms = tuple(select(strategy, config) for strategy in strategies)
    return MatchedAblationResult(
        arms=arms,
        matched={
            "seed": seed,
            "count": count,
            "budget": config.budget_snapshot,
            "candidate_pool_fingerprint": config.pool_fingerprint,
            "candidate_pool_ids": tuple(candidate_id(item) for item in candidate_pool),
        },
    )
