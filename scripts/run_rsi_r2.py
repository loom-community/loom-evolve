"""R2. Re-run the same round to resume. --verify uses only recorded replies."""

from __future__ import annotations

import json
import os
import sys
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

ROOT = Path("evidence/rsi-r2")
MODEL = "gpt-5.6-sol"
PROFILES = {1: DifficultyKnobs()}


def save(path, value):
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, indent=2) + "\n"
    if path.exists():
        if path.read_text() != encoded:
            raise RuntimeError(f"replay mismatch: {path}")
        return
    temporary = path.with_suffix(".tmp")
    temporary.write_text(encoded)
    temporary.replace(path)


def run(number, verify):
    knobs = PROFILES[number]
    if number not in range(1, 4):
        raise ValueError("round cap")
    for previous in range(1, number):
        gates = json.loads((ROOT / f"r{previous}/summary.json").read_text())["gates"]
        if not gates["complete"] or gates["passed"]:
            raise RuntimeError("previous gate does not permit another round")
    suite = BuiltinSuiteV1()
    tasks = suite.tasks("dev") + suite.tasks("validation")
    prompts = [spec.nodes[0].config["prompt"]["user"] for spec in suite.seed_specs()]
    if len({t.id for t in tasks}) != 45 or len(prompts) != 4:
        raise RuntimeError("unexpected task matrix")
    client = None
    if not verify:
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
    base = ROOT / f"r{number}"
    base.mkdir(parents=True, exist_ok=True)
    ledger = Ledger(ROOT)
    seed = 1701
    save(
        base / "protocol.json",
        {
            "model": MODEL,
            "seed": seed,
            "prompts": prompts,
            "knobs": asdict(knobs),
            "tasks": [task.id for task in tasks],
            "pricing_cny_per_million": [20, 120],
            "order": "success desc, mean score desc, seed index asc",
        },
    )

    def execute(job):
        index, task = job
        key = f"r{number}/{index}/{task.id}"
        meta = {}
        start = time.monotonic()

        def complete(prompt, *, max_tokens):
            reply = ledger.call(key, prompt, max_tokens, client)
            meta.update(
                cost=reply["cost"],
                tokens=reply["tokens"],
                response_sha256=sha256(reply["text"].encode()).hexdigest(),
                request_sha256=sha256(prompt.encode()).hexdigest(),
            )
            return reply["text"]

        result = evaluate_task(task, seed, prompts[index], complete, knobs, repair=check_repair)
        if time.monotonic() - start > 120 or not 0 <= result["score"] <= 1:
            raise RuntimeError("run gate")
        return dict(result, **meta, seed_index=index)

    jobs = [(i, task) for task in tasks for i in range(4)]
    done: dict[str, dict] = {}
    pending = jobs
    for attempt in range(10):
        failures = []
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = {pool.submit(execute, job): job for job in pending}
            for future in as_completed(futures):
                job = futures[future]
                try:
                    row = future.result()
                    done[f"{job[0]}/{job[1].id}"] = row
                except Exception as exc:
                    failures.append(job)
                    print("retry", job[1].id, type(exc).__name__, flush=True)
        print(number, len(done), ledger.totals(), flush=True)
        pending = failures
        if not pending:
            break
    rows = [done[f"{i}/{task.id}"] for task in tasks for i in range(4) if f"{i}/{task.id}" in done]
    if pending:
        (base / "partial.json").write_text(json.dumps({"completed": len(done), "pending": [t.id for _, t in pending]}, indent=2))
        raise SystemExit(f"unresolved tasks: {[t.id for _, t in pending]}")
    summary = summarize(rows)
    summary["gates"] = calibration_gates(summary)
    save(base / "rows.json", rows)
    save(base / "summary.json", summary)
    print(summary["gates"])


if __name__ == "__main__":
    run(int(sys.argv[1]), "--verify" in sys.argv)
