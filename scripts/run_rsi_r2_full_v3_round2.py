"""Final R2 round after ceef52d: extraction-only difficulty knob adjustment."""

from __future__ import annotations

import json
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path

from rsi_checker import check_repair

from loom_evolve.calibration import (
    DifficultyKnobs,
    calibration_gates,
    evaluate_task,
    summarize,
)
from loom_evolve.ledger import Ledger
from loom_evolve.real_client import Sub2APIClient, load_sub2api_key
from loom_evolve.suites import BuiltinSuiteV1

ROOT = Path("evidence/rsi-r2-full-v3-round2")
MODEL = "gpt-5.6-sol"
SEEDS = (1701, 1702, 1703, 1704)
PRIOR = {"task_runs": 840, "cost": 106.66142}
KNOBS = DifficultyKnobs(extraction_noise=16, tool_max_steps=6)


def main():
    if not os.environ.get("SUB2API_KEY"):
        raise SystemExit("SUB2API_KEY unavailable")
    client = Sub2APIClient(
        load_sub2api_key(),
        model=MODEL,
        max_retries=1,
        timeout=115,
        input_price_per_million=20,
        output_price_per_million=120,
    )
    del os.environ["SUB2API_KEY"]
    suite = BuiltinSuiteV1()
    tasks = suite.tasks("dev") + suite.tasks("validation")
    prompts = [s.nodes[0].config["prompt"]["user"] for s in suite.seed_specs()]
    ROOT.mkdir(parents=True, exist_ok=True)
    (ROOT / "protocol.json").write_text(
        json.dumps(
            {
                "protocol": "rsi-r2-full-v3-round2",
                "model": MODEL,
                "seeds": list(SEEDS),
                "task_runs": 180,
                "knobs": asdict(KNOBS),
                "prior": PRIOR,
                "append_cost_cap": 53.33858,
                "global_cost_cap": 160,
                "global_task_run_cap": 2400,
                "sealed_touched": False,
            },
            indent=2,
        )
        + "\n"
    )
    ledger = Ledger(ROOT, calls=1560, cost=53.33858, group_calls=400)
    done = {}

    def execute(job):
        i, t = job
        seed = SEEDS[i]
        key = f"final/{i}/{t.id}"
        meta = {}
        start = time.monotonic()

        def complete(prompt, *, max_tokens):
            r = ledger.call(key, prompt, max_tokens, client)
            meta.update(
                cost=r["cost"],
                tokens=r["tokens"],
                request_sha256=sha256(prompt.encode()).hexdigest(),
                response_sha256=sha256(r["text"].encode()).hexdigest(),
            )
            return r["text"]

        row = evaluate_task(t, seed, prompts[i], complete, KNOBS, repair=check_repair)
        if time.monotonic() - start > 120:
            raise RuntimeError("run gate")
        return dict(row, seed_index=i, **meta)

    pending = [(i, t) for i in range(4) for t in tasks]
    for _ in range(12):
        fail = []
        with ThreadPoolExecutor(max_workers=8) as pool:
            fs = {pool.submit(execute, j): j for j in pending}
            for f in as_completed(fs):
                try:
                    j = fs[f]
                    done[f"{j[0]}/{j[1].id}"] = f.result()
                except Exception:
                    fail.append(fs[f])
        print(len(done), ledger.totals(), flush=True)
        pending = fail
        if not pending:
            break
    if pending:
        raise SystemExit(f"unresolved tasks: {len(pending)}")
    rows = [done[f"{i}/{t.id}"] for i, t in [(i, t) for i in range(4) for t in tasks]]
    summary = summarize(rows)
    summary["gates"] = calibration_gates(summary)
    summary["prior"] = PRIOR
    summary["append_ledger"] = ledger.totals()
    summary["global_cost"] = PRIOR["cost"] + ledger.totals()["cost"]
    summary["global_task_runs"] = PRIOR["task_runs"] + len(rows)
    (ROOT / "rows.json").write_text(json.dumps(rows, indent=2, ensure_ascii=False) + "\n")
    (ROOT / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps(summary["gates"], indent=2))


if __name__ == "__main__":
    main()
