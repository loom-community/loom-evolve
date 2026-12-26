"""Adapter routing evolution through loom's runtime-enforced boundary.

Enforcement (static checks, submission journaling, promotion) lives in
``loom.workflow.governance``; this module only translates engine objects into
the runtime hook's inputs and persists the boundary journal. It adds no
policy of its own. See docs/roadmap.md R1.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from loom.core.policy import Policy
from loom.workflow import (
    BudgetLedger,
    Journal,
    MutationPolicy,
    Registry,
    SpecBoundary,
    StaticValidation,
    StructureLimits,
    Submission,
)

from .config import ExperimentConfig
from .genotype import _HARNESS_BOUNDS, Candidate


class GovernedBoundary:
    """Engine-side handle on the runtime SpecBoundary."""

    def __init__(self, config: ExperimentConfig, *, allowed_tools: set[str] | None = None,
                 journal: Journal | None = None, budget: BudgetLedger | None = None,
                 gate: Policy | None = None, registry: Registry | None = None):
        self.config = config
        self.journal = journal if journal is not None else Journal()
        policy = MutationPolicy(
            allowed_node_types=frozenset(config.allowed_node_types),
            allowed_tools=frozenset(allowed_tools if allowed_tools is not None else config.allowed_tools),
            sealed_markers=frozenset(config.sealed_markers),
            harness_bounds=dict(_HARNESS_BOUNDS),
            limits=StructureLimits(),
        )
        self._boundary = SpecBoundary(
            policy, journal=self.journal, budget=budget, gate=gate, registry=registry,
        )
        self._persisted = 0
        self._journal_path = Path(config.output_dir) / "boundary.journal.jsonl"

    def check(self, candidate: Candidate, *, known_ids: frozenset[str] = frozenset()) -> StaticValidation:
        return self._boundary.check(candidate.spec, candidate.harness, known_ids=known_ids)

    def submit(self, candidate: Candidate, *, known_ids: frozenset[str] = frozenset(),
               projected: dict[str, float | int] | None = None) -> Submission:
        try:
            return self._boundary.submit(
                candidate.candidate_id, candidate.spec, candidate.harness,
                projected=projected, known_ids=known_ids,
            )
        finally:
            self._persist()

    def promote(self, candidate_id: str, *, decided_by: str, approved: bool, note: str = "",
                archive: Any | None = None) -> int:
        try:
            seq = self._boundary.promote(
                candidate_id, decided_by=decided_by, approved=approved, note=note,
            )
            if archive is not None:
                archive.decide_promotion(candidate_id, decided_by=decided_by, approved=approved, note=note)
            return seq
        finally:
            self._persist()

    def _persist(self) -> None:
        events = self.journal.events[self._persisted:]
        if not events:
            return
        self._journal_path.parent.mkdir(parents=True, exist_ok=True)
        with self._journal_path.open("a", encoding="utf-8") as handle:
            for event in events:
                handle.write(json.dumps(event, sort_keys=True, separators=(",", ":"), default=str) + "\n")
        self._persisted = len(self.journal.events)
