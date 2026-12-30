"""Fresh-run adapter around the public workflow Runner API."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from typing import Any

from loom.workflow import Registry, Runner, WorkflowSpec

from .governor import Governor, Usage
from .integrity import IntegritySession


@dataclass(frozen=True)
class EvaluationResult:
    success: bool
    score: float
    status: str
    output: dict[str, Any]
    usage: Usage
    journal_ref: str
    journal_sha256: str
    violations: tuple[str, ...] = ()


class RunnerAdapter:
    def __init__(self, output_dir: str | Path, governor: Governor, registry: Registry | None = None,
                 *, integrity: IntegritySession | None = None):
        self.output_dir = Path(output_dir)
        self.governor = governor
        self.registry = registry
        self.integrity = integrity

    async def evaluate(self, candidate_id: str, spec: WorkflowSpec, inputs: dict[str, Any], *,
                       task_id: str, seed: int, checker=None) -> EvaluationResult:
        if self.integrity is not None:
            self.integrity.verify_before_evaluation()
        self.governor.reserve_run(candidate_id, Usage(task_runs=1))
        started = monotonic()
        run_id = f"rsi-{candidate_id[:12]}-{task_id}-{seed}"
        result = await Runner(spec, registry=self.registry).run(inputs, run_id=run_id)
        wall_s = monotonic() - started
        events = result.events
        usage = Usage(task_runs=1, steps=sum(e.get("kind") == "outcome" for e in events), wall_s=wall_s)
        self.governor.record_run(candidate_id, usage)
        output = result.outputs or result.state
        checked = checker(output) if checker else (result.status == "completed", float(result.status == "completed"))
        success, score = checked if isinstance(checked, tuple) else (bool(checked), float(bool(checked)))
        relative = Path("journals") / candidate_id / f"{task_id}-{seed}.jsonl"
        path = self.output_dir / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = "".join(json.dumps(event, sort_keys=True) + "\n" for event in events)
        path.write_text(payload, encoding="utf-8")
        digest = hashlib.sha256(payload.encode()).hexdigest()
        if self.integrity is not None:
            self.integrity.record_execution(
                candidate_id=candidate_id, task_id=task_id, seed=seed,
                journal_sha256=digest, journal_ref=path,
            )
        return EvaluationResult(success, score, result.status, output, usage, str(relative), digest)
