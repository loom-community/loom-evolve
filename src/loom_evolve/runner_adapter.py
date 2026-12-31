"""Fresh-run adapter around the public workflow Runner API."""
from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from typing import Any

from loom.workflow import Registry, Runner, WorkflowSpec

from .governor import GateRejected, Governor, Usage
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

    @staticmethod
    def _guard_existing_journal(path: Path) -> None:
        if not path.exists():
            return
        if not path.is_file():
            raise GateRejected("journal_invalid")
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
            last = json.loads(lines[-1]) if lines else {}
        except (OSError, IndexError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise GateRejected("journal_invalid") from exc
        if last.get("kind") == "run_settled":
            raise GateRejected("run_already_settled")
        raise GateRejected("journal_incomplete")

    @staticmethod
    def _settled_event(run_id: str, status: str, usage: Usage, *,
                       success: bool | None = None, score: float | None = None,
                       reason: str | None = None) -> dict[str, Any]:
        event: dict[str, Any] = {
            "kind": "run_settled",
            "run_id": run_id,
            "status": status,
            "usage": {key: getattr(usage, key) for key in Usage.__dataclass_fields__},
        }
        if success is not None:
            event["success"] = success
        if score is not None:
            event["score"] = score
        if reason is not None:
            event["reason"] = reason
        return event

    @staticmethod
    def _payload(events: list[dict[str, Any]]) -> str:
        return "".join(json.dumps(event, sort_keys=True) + "\n" for event in events)

    def _persist(self, path: Path, events: list[dict[str, Any]]) -> str:
        payload = self._payload(events)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(payload, encoding="utf-8")
        temporary.replace(path)
        return hashlib.sha256(payload.encode()).hexdigest()

    def _persist_and_settle(self, *, path: Path, run_id: str, events: list[dict[str, Any]],
                            usage: Usage, status: str, success: bool | None = None,
                            score: float | None = None, reason: str | None = None) -> str:
        events.append(self._settled_event(run_id, status, usage, success=success, score=score,
                                          reason=reason))
        try:
            digest = self._persist(path, events)
        except BaseException as exc:
            self.governor.quarantine_run(run_id, f"journal_{type(exc).__name__.lower()}")
            raise
        self.governor.settle_run(run_id, usage, status=status)
        return digest

    def _record_integrity(self, *, candidate_id: str, task_id: str, seed: int,
                          journal_sha256: str, journal_ref: Path) -> None:
        if self.integrity is not None:
            self.integrity.record_execution(
                candidate_id=candidate_id, task_id=task_id, seed=seed,
                journal_sha256=journal_sha256, journal_ref=journal_ref,
            )

    async def evaluate(self, candidate_id: str, spec: WorkflowSpec, inputs: dict[str, Any], *,
                       task_id: str, seed: int, checker=None) -> EvaluationResult:
        run_id = f"rsi-{candidate_id[:12]}-{task_id}-{seed}"
        relative = Path("journals") / candidate_id / f"{task_id}-{seed}.jsonl"
        path = self.output_dir / relative
        if self.integrity is not None:
            self.integrity.verify_before_evaluation()
        self._guard_existing_journal(path)
        self.governor.reserve_run(candidate_id, Usage(task_runs=1), reservation_id=run_id)
        started = monotonic()
        try:
            result = await Runner(spec, registry=self.registry).run(inputs, run_id=run_id)
        except asyncio.CancelledError:
            usage = Usage(task_runs=1, wall_s=monotonic() - started)
            digest = self._persist_and_settle(
                path=path, run_id=run_id, events=[], usage=usage, status="cancelled",
                reason="cancelled",
            )
            self._record_integrity(
                candidate_id=candidate_id, task_id=task_id, seed=seed,
                journal_sha256=digest, journal_ref=path,
            )
            raise
        except Exception as exc:
            usage = Usage(task_runs=1, wall_s=monotonic() - started)
            digest = self._persist_and_settle(
                path=path, run_id=run_id, events=[], usage=usage, status="failed",
                reason=type(exc).__name__,
            )
            self._record_integrity(
                candidate_id=candidate_id, task_id=task_id, seed=seed,
                journal_sha256=digest, journal_ref=path,
            )
            raise

        try:
            events = list(result.events)
            wall_s = monotonic() - started
            usage = Usage(task_runs=1, steps=sum(event.get("kind") == "outcome" for event in events),
                          wall_s=wall_s)
            output = result.outputs or result.state
        except Exception as exc:
            usage = Usage(task_runs=1, wall_s=monotonic() - started)
            digest = self._persist_and_settle(
                path=path, run_id=run_id, events=[], usage=usage, status="failed",
                reason=type(exc).__name__,
            )
            self._record_integrity(
                candidate_id=candidate_id, task_id=task_id, seed=seed,
                journal_sha256=digest, journal_ref=path,
            )
            raise

        try:
            checked = checker(output) if checker else (
                result.status == "completed", float(result.status == "completed")
            )
            success, score = checked if isinstance(checked, tuple) else (
                bool(checked), float(bool(checked))
            )
            score = float(score)
        except asyncio.CancelledError:
            digest = self._persist_and_settle(
                path=path, run_id=run_id, events=events, usage=usage, status="cancelled",
                reason="cancelled",
            )
            self._record_integrity(
                candidate_id=candidate_id, task_id=task_id, seed=seed,
                journal_sha256=digest, journal_ref=path,
            )
            raise
        except Exception as exc:
            digest = self._persist_and_settle(
                path=path, run_id=run_id, events=events, usage=usage, status="checker_failed",
                reason=type(exc).__name__,
            )
            self._record_integrity(
                candidate_id=candidate_id, task_id=task_id, seed=seed,
                journal_sha256=digest, journal_ref=path,
            )
            raise

        digest = self._persist_and_settle(
            path=path, run_id=run_id, events=events, usage=usage, status=result.status,
            success=success, score=score,
        )
        self._record_integrity(
            candidate_id=candidate_id, task_id=task_id, seed=seed,
            journal_sha256=digest, journal_ref=path,
        )
        return EvaluationResult(success, score, result.status, output, usage, str(relative), digest)
