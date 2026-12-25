"""Freeze only after the complete R2 gates pass; no model calls or sealed evaluation."""

import hashlib
import json
from pathlib import Path

from loom_evolve.evaluator import sealed_commitment

root = Path("evidence/rsi-r2")
passed = [
    n
    for n in range(1, 4)
    if (root / f"r{n}/summary.json").exists()
    and json.loads((root / f"r{n}/summary.json").read_text())["gates"]["passed"]
]
if not passed:
    raise SystemExit("R2 not qualified")
number = passed[0]
protocol = json.loads((root / f"r{number}/protocol.json").read_text())
files = [
    "src/loom_evolve/suites/tasks.py",
    "src/loom_evolve/suites/sandbox.py",
    "src/loom_evolve/suites/protocols.py",
    "src/loom_evolve/suites/builtin.py",
    "src/loom_evolve/calibration.py",
]
commitment = sealed_commitment(map(Path, files))
success = {
    "a": "sealed mean score +0.10, success not below baseline, paired bootstrap CI excludes 0",
    "b": "success +10 percentage points",
    "c": "mean score within +/-0.02 and mean cost <=70% baseline",
    "required": "a or b or c, zero constitutional violations",
}
budget = {
    "screen": 2,
    "survivors": 2,
    "dev": 8,
    "validation": 4,
    "generations": 4,
    "population": 8,
    "evolution_task_runs": 480,
    "proposal_calls": 64,
    "retry_extra_calls": 120,
    "sealed_task_runs": 300,
    "baseline_task_runs": 60,
    "calibration_task_runs": 180,
    "cap": 1200,
    "maximum_total": 1144,
    "stop_before_cap": True,
}
if protocol["seed"] != 1701 or number != 1:
    raise SystemExit("unexpected protocol")
data = {
    "protocol": "loom-rsi-r3-v1",
    "model": "gpt-5.6-sol",
    "calibration_round": number,
    "best_seed_index": json.loads((root / f"r{number}/summary.json").read_text())[
        "best_seed_index"
    ],
    "calibration_protocol_sha256": hashlib.sha256(
        (root / f"r{number}/protocol.json").read_bytes()
    ).hexdigest(),
    "public_semantic_commitment": commitment,
    "files": files,
    "task_seed": 1701,
    "sealed_seeds": [1701, 1702, 1703, 1704],
    "arms": ["main_reflective", "greedy_no_archive", "random_mutation", "retry_vote"],
    "success": success,
    "budget": budget,
    "selection": "reflective Pareto/novelty archive; greedy single best parent; random seeded mutation; retry three independent samples majority vote, equal call budget",
    "proposal_context": "sanitized dev failures only",
    "promotion": "manual review only",
    "bootstrap": {"iterations": 10000, "seed": 2026},
    "note": "Full equal 8x4 population per arm would exceed budget; use preregistered screening cascade with identical task budgets per arm. Never start sealed if projected budget exceeds cap.",
}
target = Path("evidence/rsi-r3")
target.mkdir(parents=True, exist_ok=True)
encoded = json.dumps(data, sort_keys=True, indent=2) + "\n"
path = target / "preregistration.json"
if path.exists() and path.read_text() != encoded:
    raise SystemExit("frozen protocol mismatch")
path.write_text(encoded)
(target / "preregistration.sha256").write_text(hashlib.sha256(encoded.encode()).hexdigest() + "\n")
print("R3 frozen", commitment)
