"""RSI CLI skeleton. Run configuration remains a programmatic v0.1 API."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .archive import Archive


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m loom_evolve")
    commands = parser.add_subparsers(dest="command", required=True)
    report = commands.add_parser("report")
    report.add_argument("experiment_dir", type=Path)
    promote = commands.add_parser("promote")
    promote.add_argument("experiment_dir", type=Path)
    promote.add_argument("candidate_id")
    promote.add_argument("--by", required=True, dest="decided_by")
    promote.add_argument("--note", default="")
    commands.add_parser("run").add_argument("--config", type=Path, required=True)
    replay = commands.add_parser("replay")
    replay.add_argument("experiment_dir", type=Path)
    replay.add_argument("candidate_id")
    replay.add_argument("task_id")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "report":
        path = args.experiment_dir / "report.json"
        print(path.read_text(encoding="utf-8"))
        return 0
    if args.command == "promote":
        if not (args.experiment_dir / "archive.sqlite").is_file():
            print("no archive.sqlite found in experiment directory", file=sys.stderr)
            return 1
        archive = Archive(args.experiment_dir)
        candidates = archive.rows("candidates")
        if not any(row["id"] == args.candidate_id for row in candidates):
            print(f"unknown candidate: {args.candidate_id}", file=sys.stderr)
            return 1
        if not any(
            row["id"] == args.candidate_id and row["status"] == "finalist"
            for row in candidates
        ):
            print("no recorded finalist for candidate; only finalists may be approved", file=sys.stderr)
            return 1
        archive.decide_promotion(
            args.candidate_id, decided_by=args.decided_by, approved=True, note=args.note
        )
        print("approval recorded; no deployment was performed")
        return 0
    if args.command == "replay":
        matches = sorted((args.experiment_dir / "journals" / args.candidate_id).glob(f"{args.task_id}-*.jsonl"))
        print(json.dumps([str(path.relative_to(args.experiment_dir)) for path in matches]))
        return 0 if matches else 1
    raise SystemExit("v0.1 run CLI is a skeleton; construct EvolutionExperiment explicitly")
