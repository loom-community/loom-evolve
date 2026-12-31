"""GEPA-compatible two-method adapter over the governed evaluation path.

Protocol-compatible with gepa-ai/gepa's ``GEPAAdapter`` (duck-typed, no hard
dependency): ``evaluate(batch, candidate, capture_traces)`` returns an
``EvaluationBatch`` and ``make_reflective_dataset(...)`` returns per-component
records built exclusively from ``SealedEval.sanitized_failure`` whitelist
fields. Only dev-split failures may enter reflective data; sealed and
validation trajectories are rejected. When a ``GovernedBoundary`` is attached,
every candidate must be submitted through the runtime hook before any
executor call; rejection propagates as ``GateRejected``.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .boundary import GovernedBoundary
from .evaluator import EvaluationTask, Executor, sanitized_failure
from .genotype import Candidate, SetHarnessParam, SetPrompt, apply_patch

_REFLECTIVE_FIELDS = ("task_id", "input_sha256", "output", "success", "score", "error_categories")


@dataclass(frozen=True)
class EvaluationBatch:
    """Attribute-compatible with gepa's EvaluationBatch (outputs/scores/trajectories)."""

    outputs: list[Any]
    scores: list[float]
    trajectories: list[dict[str, Any]] | None = None
    objective_scores: list[dict[str, float]] | None = None


def candidate_from_components(
    base_candidate: Candidate,
    components: Mapping[str, object],
) -> Candidate:
    """Translate a GEPA component mapping into a governed candidate.

    Prompt components use their llm/agent node id. Harness components use the
    ``harness:<key>`` form and may provide a numeric value as text, matching
    GEPA's ``dict[str, str]`` candidate shape.
    """
    prompt_nodes = {
        node.id for node in base_candidate.spec.nodes if node.type in {"llm", "agent"}
    }
    operations: list[SetPrompt | SetHarnessParam] = []
    for name, value in components.items():
        if name in prompt_nodes:
            if not isinstance(value, str):
                raise ValueError(f"component {name} must be text")
            operations.append(SetPrompt(node_id=name, text=value))
            continue
        if not isinstance(name, str) or not name.startswith("harness:"):
            raise ValueError(f"unknown component: {name}")
        key = name.removeprefix("harness:")
        if key not in base_candidate.harness:
            raise ValueError(f"unknown component: {name}")
        if isinstance(value, bool):
            raise ValueError(f"invalid value for {name}")
        if isinstance(value, str):
            try:
                value = int(value)
            except ValueError:
                try:
                    value = float(value)
                except ValueError:
                    raise ValueError(f"invalid value for {name}") from None
        if not isinstance(value, (int, float)):
            raise ValueError(f"invalid value for {name}")
        operations.append(SetHarnessParam(key=key, value=value))

    spec, harness = apply_patch(base_candidate.spec, base_candidate.harness, operations)
    return Candidate(
        spec,
        harness,
        parent_ids=(base_candidate.candidate_id,),
        patch=tuple(operations),
        proposer="gepa",
        generation=base_candidate.generation + 1,
    )


class LoomEvolveGEPAAdapter:
    """Let an external GEPA-style optimizer drive governed candidate evaluation.

    Batch items are ``EvaluationTask``-shaped objects (id/split/build_input/check).
    Trajectories carry journal references and, for dev failures only, the
    sanitized failure payload; raw inputs and sealed content never enter them.
    Component names map to candidate fields: llm/agent node ids address prompts,
    ``harness:<key>`` addresses harness parameters.
    """

    def __init__(
        self,
        executor: Executor,
        *,
        boundary: GovernedBoundary | None = None,
        seed: int = 0,
        base_candidate: Candidate | None = None,
    ):
        self.executor = executor
        self.boundary = boundary
        self.seed = seed
        self.base_candidate = base_candidate

    def _as_candidate(self, candidate: Candidate | Mapping[str, object]) -> Candidate:
        if isinstance(candidate, Candidate):
            return candidate
        if self.base_candidate is None:
            raise ValueError("base_candidate is required for GEPA component mappings")
        return candidate_from_components(self.base_candidate, candidate)

    def evaluate(
        self,
        batch: Sequence[EvaluationTask],
        candidate: Candidate | Mapping[str, object],
        capture_traces: bool = False,
    ) -> EvaluationBatch:
        candidate = self._as_candidate(candidate)
        if self.boundary is not None:
            self.boundary.submit(candidate)
        outputs: list[Any] = []
        scores: list[float] = []
        trajectories: list[dict[str, Any]] | None = [] if capture_traces else None
        for task in batch:
            run = self.executor(candidate, task, self.seed, task.build_input(self.seed))
            checked = task.check(run.output)
            outputs.append(run.output)
            scores.append(float(checked.score))
            if trajectories is not None:
                failure = None
                if task.split == "dev" and not checked.success:
                    failure = sanitized_failure(task, self.seed, run.output, checked)
                trajectories.append({
                    "task_id": task.id,
                    "split": task.split,
                    "seed": self.seed,
                    "success": bool(checked.success),
                    "journal_ref": run.journal_ref,
                    "failure": failure,
                })
        return EvaluationBatch(outputs=outputs, scores=scores, trajectories=trajectories)

    def component_names(self, candidate: Candidate) -> set[str]:
        names = {node.id for node in candidate.spec.nodes if node.type in {"llm", "agent"}}
        names.update(f"harness:{key}" for key in candidate.harness)
        return names

    def make_reflective_dataset(
        self,
        candidate: Candidate | Mapping[str, object],
        eval_batch: EvaluationBatch,
        components_to_update: Sequence[str],
    ) -> dict[str, list[dict[str, Any]]]:
        candidate = self._as_candidate(candidate)
        if eval_batch.trajectories is None:
            raise ValueError("reflective data requires evaluate(..., capture_traces=True)")
        records: list[dict[str, Any]] = []
        for trajectory in eval_batch.trajectories:
            if trajectory["split"] != "dev":
                raise ValueError("only dev split failures may enter reflective data")
            failure = trajectory.get("failure")
            if trajectory["success"] or failure is None:
                continue
            records.append({key: failure[key] for key in _REFLECTIVE_FIELDS if key in failure})
        available = self.component_names(candidate)
        dataset: dict[str, list[dict[str, Any]]] = {}
        for component in components_to_update:
            if component not in available:
                raise ValueError(f"unknown component: {component}")
            dataset[component] = [dict(record) for record in records]
        return dataset
