"""Approved 60-task post-fix probe. It stops after this matrix."""

from __future__ import annotations

import json
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from hashlib import sha256
from pathlib import Path

from rsi_checker import check_repair

from loom_evolve.calibration import DifficultyKnobs, evaluate_task, run_tool_plan, summarize
from loom_evolve.ledger import Ledger
from loom_evolve.real_client import Sub2APIClient, load_sub2api_key
from loom_evolve.suites import BuiltinSuiteV1

ROOT = Path("evidence/rsi-r2-probe2")
MODEL = "gpt-5.6-sol"
SEEDS = (1701, 1702, 1703, 1704)


def recover():
    """Recompute completed rows from cached ledger replies without network calls."""
    suite = BuiltinSuiteV1()
    selected = []
    for category in ("extraction", "tool_workflow", "code_repair"):
        pool = [
            t
            for split in ("dev", "validation")
            for t in suite.tasks(split)
            if t.category == category
        ]
        selected.extend(pool[:5])
    ledger = Ledger(ROOT, calls=60, cost=10, group_calls=60)
    rows = []
    latest = {}
    for line in (ROOT / "ledger.jsonl").read_text().splitlines():
        item = json.loads(line)
        if item["type"] == "complete":
            latest[item["key"]] = item
    for seed_index, task in [(i, t) for i in range(4) for t in selected]:
        item = latest.get(f"probe/{seed_index}/{task.id}")
        if item is None:
            continue
        text = item["result"]["text"]
        try:
            output, _ = json.JSONDecoder().raw_decode(text)
        except json.JSONDecodeError:
            continue
        seed = SEEDS[seed_index]
        if task.category == "tool_workflow":
            checked = task.check(run_tool_plan(task, seed, output, max_steps=8))
        elif task.category == "code_repair":
            checked = check_repair(task, seed, output)
        else:
            checked = task.check(output)
        rows.append(
            {
                "task": task.id,
                "split": task.split,
                "category": task.category,
                "seed": seed,
                "success": checked.success,
                "score": checked.score,
                "errors": list(checked.error_categories),
                "seed_index": seed_index,
                "cost": item["result"]["cost"],
                "tokens": item["result"]["tokens"],
            }
        )
    rows.sort(key=lambda r: (r["seed_index"], r["task"]))
    summary = summarize(rows)
    summary["probe_cost"] = ledger.totals()["cost"]
    summary["probe_ledger"] = ledger.totals()
    summary["prior_calibration"] = {"task_runs": 180, "cost": 22.06996}
    (ROOT / "rows.json").write_text(json.dumps(rows, indent=2, ensure_ascii=False) + "\n")
    (ROOT / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps(summary, indent=2))


def main():
    if "--recover" in os.sys.argv:
        recover()
        return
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
    selected = []
    for category in ("extraction", "tool_workflow", "code_repair"):
        pool = [
            t
            for split in ("dev", "validation")
            for t in suite.tasks(split)
            if t.category == category
        ]
        selected.extend(pool[:5])
    if len(selected) != 15:
        raise SystemExit("unexpected probe matrix")
    ROOT.mkdir(parents=True, exist_ok=True)
    protocol = {
        "protocol": "rsi-r2-fix-probe-v2",
        "model": MODEL,
        "seeds": list(SEEDS),
        "tasks": [t.id for t in selected],
        "task_runs": 60,
        "cost_cap": 10,
        "prior_calibration_cost": 22.06996,
        "global_cost_cap": 50,
        "sealed_touched": False,
        "stop_after_probe": True,
    }
    encoded = json.dumps(protocol, sort_keys=True, indent=2) + "\n"
    (ROOT / "protocol.json").write_text(encoded)
    (ROOT / "protocol.sha256").write_text(sha256(encoded.encode()).hexdigest() + "\n")
    ledger = Ledger(ROOT, calls=240, cost=10, group_calls=60)
    prompts = [s.nodes[0].config["prompt"]["user"] for s in suite.seed_specs()]
    knobs = DifficultyKnobs()

    def run(job):
        seed_index, task = job
        seed = SEEDS[seed_index]
        key = f"probe/{seed_index}/{task.id}"
        meta = {}

        def complete(prompt, *, max_tokens):
            reply = ledger.call(key, prompt, max_tokens, client)
            meta.update(
                cost=reply["cost"],
                tokens=reply["tokens"],
                request_sha256=sha256(prompt.encode()).hexdigest(),
                response_sha256=sha256(reply["text"].encode()).hexdigest(),
            )
            return reply["text"]

        row = evaluate_task(task, seed, prompts[seed_index], complete, knobs, repair=check_repair)
        return dict(row, seed_index=seed_index, **meta)

    jobs = [(index, task) for index in range(4) for task in selected]
    existing = {key for key, item in ledger._state()[2].items() if item.get("type") == "complete"}
    jobs = [job for job in jobs if f"probe/{job[0]}/{job[1].id}" not in existing]
    rows = []
    failures = list(jobs)
    for _ in range(4):
        next_failures = []
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = {pool.submit(run, job): job for job in failures}
            for future in as_completed(futures):
                try:
                    rows.append(future.result())
                except Exception as exc:
                    next_failures.append(futures[future])
                    print("probe retry", type(exc).__name__, flush=True)
        failures = next_failures
        if not failures:
            break
    if failures:
        raise SystemExit(f"probe unresolved: {[task.id for _, task in failures]}")
    rows.sort(key=lambda r: (r["seed_index"], r["task"]))
    summary = summarize(rows)
    summary["probe_cost"] = ledger.totals()["cost"]
    summary["probe_ledger"] = ledger.totals()
    summary["prior_calibration"] = {"task_runs": 180, "cost": 22.06996}
    (ROOT / "rows.json").write_text(json.dumps(rows, indent=2, ensure_ascii=False) + "\n")
    (ROOT / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps({"summary": summary, "ledger": ledger.totals()}, indent=2))


if __name__ == "__main__":
    main()
