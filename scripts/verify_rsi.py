"""Independent recompute + ledger integrity check. No model calls, no key."""
from __future__ import annotations

import json
from pathlib import Path

from loom_evolve.calibration import calibration_gates, summarize
from loom_evolve.ledger import Ledger, digest, encode


def check_chain(path: Path) -> int:
    previous = "0" * 64
    n = 0
    for line in path.read_text().splitlines():
        row = json.loads(line)
        checksum = row.pop("hash")
        if checksum != digest(previous + encode(row)):
            raise SystemExit(f"ledger chain broken at line {n}")
        previous = checksum
        n += 1
    return n


def main():
    root = Path("evidence/rsi-r2")
    n = check_chain(root / "ledger.jsonl")
    print("ledger lines", n, "totals", Ledger(root).totals())
    for rnd in (1, 2, 3):
        rows_path = root / f"r{rnd}/rows.json"
        if not rows_path.exists():
            continue
        rows = json.loads(rows_path.read_text())
        summary = summarize(rows)
        gates = calibration_gates(summary)
        stored = json.loads((root / f"r{rnd}/summary.json").read_text())
        ok = gates == stored["gates"] and summary["best_seed_index"] == stored["best_seed_index"]
        print(f"r{rnd}", "recompute_ok", ok, "gates", gates)
        for i, s in summary["per_seed"].items():
            print("  seed", i, "rate", round(s["rate"], 3), "mean", round(s["mean_score"], 3),
                  {c: round(v["rate"], 3) for c, v in s["by_category"].items()})


if __name__ == "__main__":
    main()
