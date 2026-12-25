"""R4 four-arm experiment under the frozen R3 preregistration. Resumable."""
from __future__ import annotations

import json
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from hashlib import sha256
from pathlib import Path

from rsi_checker import check_repair

from loom_evolve.calibration import DifficultyKnobs, evaluate_task
from loom_evolve.evaluator import verify_sealed_commitment
from loom_evolve.experiment_stats import paired_bootstrap
from loom_evolve.genotype import Candidate, static_validate
from loom_evolve.ledger import Ledger
from loom_evolve.proposer import propose_random, propose_reflective
from loom_evolve.real_client import Sub2APIClient, load_sub2api_key
from loom_evolve.selector import Fitness, select_parents
from loom_evolve.suites import BuiltinSuiteV1

ROOT = Path("evidence/rsi-r4")
PREREG = Path("evidence/rsi-r3/preregistration.json")
MODEL = "gpt-5.6-sol"
KNOBS = DifficultyKnobs()
ARMS = ("main_reflective", "greedy_no_archive", "random_mutation")


def wilson(k, n):
    if not n:
        return (0.0, 0.0)
    z = 1.959963984540054
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / d
    return (c - h, c + h)


def main():
    prereg = json.loads(PREREG.read_text())
    digest = sha256(PREREG.read_bytes()).hexdigest()
    if digest != Path("evidence/rsi-r3/preregistration.sha256").read_text().split()[0]:
        raise SystemExit("preregistration hash mismatch")
    if not verify_sealed_commitment(map(Path, prereg["files"]), prereg["public_semantic_commitment"]):
        raise SystemExit("semantic commitment mismatch")
    if not os.environ.get("SUB2API_KEY"):
        raise SystemExit("SUB2API_KEY unavailable")
    client = Sub2APIClient(load_sub2api_key(), model=MODEL, max_retries=1, timeout=115,
                           input_price_per_million=20, output_price_per_million=120)
    del os.environ["SUB2API_KEY"]
    r2 = Ledger(Path("evidence/rsi-r2")).totals()
    ledger = Ledger(ROOT, calls=1200 - r2["calls"], cost=50 - r2["cost"], group_calls=400)
    suite = BuiltinSuiteV1()
    dev = suite.tasks("dev")
    val = suite.tasks("validation")
    seeds = [Candidate(s, {"max_steps": 20}, proposer="seed") for s in suite.seed_specs()]
    best = seeds[prereg["best_seed_index"]]
    allowed = {"llm", "agent", "rule", "gate", "branch"}
    tools = {t.name for t in suite.allowed_tools()}
    markers = {"sealed", "hidden_answer", "evaluation_key"}
    task_seed = prereg["task_seed"]
    candidates: dict[str, Candidate] = {c.candidate_id: c for c in seeds}
    rows: list[dict] = []

    def score(arm, cand, task, seed, tag):
        key = f"{arm}/{cand.candidate_id[:12]}/{tag}/{task.id}/{seed}"
        meta = {}

        def complete(prompt, *, max_tokens):
            reply = ledger.call(key, prompt, max_tokens, client)
            meta.update(cost=reply["cost"], tokens=reply["tokens"])
            return reply["text"]

        result = evaluate_task(task, seed, cand.spec.nodes[0].config["prompt"]["user"],
                               complete, KNOBS, repair=check_repair)
        row = dict(result, arm=arm, candidate_id=cand.candidate_id, tag=tag, **meta)
        rows.append(row)
        return row

    def run_batch(jobs):
        pending = jobs
        for _ in range(6):
            failures = []
            with ThreadPoolExecutor(max_workers=4) as pool:
                futures = {pool.submit(score, *j): j for j in pending}
                for f in as_completed(futures):
                    try:
                        f.result()
                    except Exception as exc:
                        failures.append(futures[f])
                        print("retry", type(exc).__name__, flush=True)
            pending = failures
            if not pending:
                return
        raise SystemExit(f"unresolved {len(pending)}")

    def propose(arm, parent, gen, index, failures):
        if arm == "random_mutation":
            p = propose_random(parent, seed=1700 + gen * 10 + index, generation=gen)
            return p.candidate or parent
        context = {"candidate_id": parent.candidate_id,
                   "spec": parent.spec.model_dump(mode="json"),
                   "harness": dict(parent.harness),
                   "dev_failures": [{"task_id": r["task"], "score": r["score"],
                                     "error_categories": r["errors"]} for r in failures if not r["success"]][:6]}
        key = f"proposal/{arm}/{gen}/{index}"
        prompt = ("Return JSON only with keys operations (array, <=3 legal patch ops) and rationale. "
                  "Never mention sealed data.\n" + json.dumps(context, sort_keys=True))
        reply = ledger.call(key, prompt, 800, client)
        try:
            response = json.loads(reply["text"])
        except ValueError:
            response = {"operations": []}
        p = propose_reflective(parent, [], model=lambda _c, r=response: (r, reply["tokens"], reply["cost"]),
                               generation=gen, proposer_name=MODEL)
        cand = p.candidate
        if cand is None:
            cand = propose_random(parent, seed=9000 + gen * 10 + index, generation=gen).candidate or parent
        v = static_validate(cand.spec, cand.harness, allowed_node_types=allowed,
                            allowed_tools=tools, sealed_markers=markers)
        if not v.valid or v.constitutional_violations:
            cand = propose_random(parent, seed=5000 + gen * 10 + index, generation=gen).candidate or parent
        candidates[cand.candidate_id] = cand
        return cand

    screen = dev[:2]
    full = dev[:8] + val[:4]
    finalists = {}
    for arm in ARMS:
        parents = [best]
        best_fit = None
        for gen in range(1, 5):
            children = []
            for index in range(8):
                parent = parents[index % len(parents)]
                failures = [r for r in rows if r["candidate_id"] == parent.candidate_id and r["split"] == "dev"]
                children.append(propose(arm, parent, gen, index, failures))
            screen_rows = {}
            run_batch([(arm, c, t, task_seed, f"g{gen}-screen") for c in children for t in screen])
            for c in children:
                rs = [r for r in rows if r["candidate_id"] == c.candidate_id and r["tag"] == f"g{gen}-screen"]
                screen_rows[c.candidate_id] = (sum(r["success"] for r in rs), sum(r["score"] for r in rs))
            keep = sorted(children, key=lambda c: screen_rows[c.candidate_id], reverse=True)[:2]
            run_batch([(arm, c, t, task_seed, f"g{gen}-full") for c in keep for t in full])
            fits = []
            for c in keep:
                rs = [r for r in rows if r["candidate_id"] == c.candidate_id and r["tag"] == f"g{gen}-full"]
                fit = Fitness(c, sum(r["score"] for r in rs) / len(rs),
                              sum(r["cost"] for r in rs) / len(rs), 1,
                              sum(r["success"] for r in rs) / len(rs))
                fits.append(fit)
                if best_fit is None or (fit.success_rate, fit.mean_score) > (best_fit.success_rate, best_fit.mean_score):
                    best_fit = fit
            if arm == "greedy_no_archive":
                parents = [max(fits, key=lambda f: (f.success_rate, f.mean_score)).candidate]
            else:
                parents = [f.candidate for f in select_parents(fits, 2)] or [best]
            print(arm, gen, ledger.totals(), flush=True)
        finalists[arm] = best_fit.candidate
    finalists["retry_vote"] = best

    sealed = suite.tasks("sealed")
    sealed_seeds = prereg["sealed_seeds"]
    if not verify_sealed_commitment(map(Path, prereg["files"]), prereg["public_semantic_commitment"]):
        raise SystemExit("sealed commitment changed")
    for arm, cand in finalists.items():
        jobs = [(arm, cand, t, s, "sealed") for t in sealed for s in sealed_seeds]
        if arm == "retry_vote":
            jobs = [(arm, cand, t, s, f"sealed-v{v}") for t in sealed for s in sealed_seeds for v in range(3)]
        run_batch(jobs)
    run_batch([("best_seed_baseline", best, t, s, "sealed") for t in sealed for s in sealed_seeds])

    report(finalists, best, prereg, ledger, r2, rows, candidates)


def report(finalists, best, prereg, ledger, r2, rows, candidates):
    summary = {}
    base = {(r["task"], r["seed"]): r for r in rows if r["arm"] == "best_seed_baseline"}
    for arm in (*ARMS, "retry_vote", "best_seed_baseline"):
        rs = [r for r in rows if r["arm"] == arm and r["tag"].startswith("sealed")]
        if arm == "retry_vote":
            grouped = {}
            for r in rs:
                grouped.setdefault((r["task"], r["seed"]), []).append(r)
            rs = [{"task": k[0], "seed": k[1], "success": sum(x["success"] for x in v) >= 2,
                       "score": sum(x["score"] for x in v) / len(v), "cost": sum(x["cost"] for x in v)}
                  for k, v in grouped.items()]
        k = sum(r["success"] for r in rs)
        n = len(rs)
        lo, hi = wilson(k, n)
        summary[arm] = {"successes": k, "total": n, "rate": k / n if n else 0,
                        "wilson95": [lo, hi], "mean_score": sum(r["score"] for r in rs) / n if n else 0,
                        "mean_cost": sum(r["cost"] for r in rs) / n if n else 0,
                        "paired": paired_bootstrap([r["success"] for r in rs],
                                                   [base[(r["task"], r["seed"])]["success"] for r in rs]) if arm != "best_seed_baseline" and n else None}
    baseline = summary["best_seed_baseline"]
    evolved = max((summary[a] for a in ARMS), key=lambda x: x["rate"])
    a = evolved["mean_score"] - baseline["mean_score"] >= 0.10 and evolved["rate"] >= baseline["rate"] and evolved["paired"]["ci95"][0] > 0
    b = evolved["rate"] - baseline["rate"] >= 0.10
    c = abs(evolved["mean_score"] - baseline["mean_score"]) <= 0.02 and evolved["mean_cost"] <= 0.7 * baseline["mean_cost"]
    success = (a or b or c)
    out = {"summary": summary, "success": success, "criteria": {"a": a, "b": b, "c": c},
           "ledger": ledger.totals(), "calibration_ledger": r2,
           "finalists": {k: v.candidate_id for k, v in finalists.items()},
           "candidates": sorted(candidates), "promotion": "manual review only; none promoted"}
    ROOT.mkdir(parents=True, exist_ok=True)
    (ROOT / "results.json").write_text(json.dumps(out, indent=2, sort_keys=True))
    (ROOT / "rows.json").write_text(json.dumps(rows, indent=2))
    print("SUCCESS", success, out["criteria"])

if __name__ == "__main__":
    main()
