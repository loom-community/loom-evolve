"""Markdown/JSON experiment reporting; promotion remains an explicit human act."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .archive import Archive
from .integrity import IntegritySession


@dataclass(frozen=True)
class ExperimentReport:
    output_dir: Path
    experiment_id: str
    generations_completed: int
    stop_reason: str
    finalists: tuple[str, ...]
    budget: dict[str, Any]

    def summary(self) -> str:
        return (f"RSI experiment {self.experiment_id}: {self.generations_completed} generations; "
                f"stop={self.stop_reason}; finalists={len(self.finalists)} (approval required)")

    def promote(self, candidate_id: str, *, approved_by: str, note: str = "") -> None:
        if candidate_id not in self.finalists:
            raise ValueError("only reported finalists may be submitted for approval")
        Archive(self.output_dir).decide_promotion(
            candidate_id, decided_by=approved_by, approved=True, note=note
        )


def build_report(archive: Archive, *, experiment_id: str, generations_completed: int,
                 stop_reason: str, finalists: list[str], budget: dict[str, Any],
                 integrity: IntegritySession | None = None) -> ExperimentReport:
    if integrity is not None:
        integrity.verify_before_report()
    report = ExperimentReport(archive.output_dir, experiment_id, generations_completed,
                              stop_reason, tuple(finalists), budget)
    data = {
        "experiment_id": experiment_id, "generations_completed": generations_completed,
        "stop_reason": stop_reason, "finalists": finalists, "budget": budget,
        "promotion": "No candidate was promoted. Explicit human approval is required.",
    }
    (archive.output_dir / "report.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
    lines = [f"# RSI experiment `{experiment_id}`", "", report.summary(), "",
             "## Finalists (pending human approval)", ""]
    lines.extend(f"- `{candidate_id}`" for candidate_id in finalists)
    lines.extend(["", "No candidate was automatically promoted."])
    (archive.output_dir / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report
