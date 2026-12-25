"""R2 full four-seed calibration after the approved budget increase."""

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

ROOT = Path("evidence/rsi-r2-unlimited")
MODEL = "gpt-5.6-sol"
SEEDS = (1701, 1702, 1703, 1704)
PRIOR = {"task_runs": 660, "cost": 81.83}
KNOBS = DifficultyKnobs()


def save(path, value):
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, indent=2) + "\n"
    if path.exists() and path.read_text() != encoded:
        raise RuntimeError(f"replay mismatch: {path}")
    path.write_text(encoded)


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
    if len(tasks) != 45 or len(prompts) != 4:
        raise SystemExit("unexpected calibration matrix")
    ROOT.mkdir(parents=True, exist_ok=True)
    save(
        ROOT / "protocol.json",
        {
            "protocol": "rsi-r2-full-v3",
            "model": MODEL,
            "seeds": list(SEEDS),
            "task_runs": 180,
            "tasks": [t.id for t in tasks],
            "knobs": asdict(KNOBS),
            "prior": PRIOR,
            "append_cost_cap": 78.17,
            "global_cost_cap": 90,
            "global_task_run_cap": 1600,
            "sealed_touched": False,
        },
    )
    ledger = Ledger(ROOT)  # no caps: record-only unlimited accounting
    done: dict[str, dict] = {}
    jobs = [(i, task) for i in range(4) for task in tasks]

    def execute(job):
        index, task = job
        seed = SEEDS[index]
        key = f"full/{index}/{task.id}"
        meta = {}
        start = time.monotonic()

        def complete(prompt, *, max_tokens):
            reply = ledger.call(key, prompt, max_tokens, client)
            meta.update(
                cost=reply["cost"],
                tokens=reply["tokens"],
                request_sha256=sha256(prompt.encode()).hexdigest(),
                response_sha256=sha256(reply["text"].encode()).hexdigest(),
            )
            return reply["text"]

        result = evaluate_task(task, seed, prompts[index], complete, KNOBS, repair=check_repair)
        if time.monotonic() - start > 120:
            raise RuntimeError("run gate")
        return dict(result, seed_index=index, **meta)

    pending = jobs
    for attempt in range(12):
        failures = []
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = {pool.submit(execute, job): job for job in pending}
            for future in as_completed(futures):
                job = futures[future]
                try:
                    done[f"{job[0]}/{job[1].id}"] = future.result()
                except Exception as exc:
                    failures.append(job)
                    print("retry", job[0], job[1].id, type(exc).__name__, flush=True)
        print("progress", len(done), ledger.totals(), flush=True)
        pending = failures
        if not pending:
            break
    rows = [done[f"{i}/{task.id}"] for i, task in jobs if f"{i}/{task.id}" in done]
    if pending:
        save(
            ROOT / "partial.json",
            {
                "completed": len(done),
                "pending": [f"{i}/{t.id}" for i, t in pending],
                "ledger": ledger.totals(),
            },
        )
        raise SystemExit(f"unresolved tasks: {len(pending)}")
    summary = summarize(rows)
    summary["gates"] = calibration_gates(summary)
    summary["prior"] = PRIOR
    summary["append_ledger"] = ledger.totals()
    summary["global_cost"] = PRIOR["cost"] + ledger.totals()["cost"]
    summary["global_task_runs"] = PRIOR["task_runs"] + len(rows)
    save(ROOT / "rows.json", rows)
    save(ROOT / "summary.json", summary)
    print(json.dumps(summary["gates"], indent=2))


if __name__ == "__main__":
    main()
