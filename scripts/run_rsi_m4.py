"""Pre-registered, globally governed M4 real-model experiment runner."""
from __future__ import annotations

import hashlib
import json
import math
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

from loom_evolve import Archive, Candidate, ExperimentConfig
from loom_evolve.evaluator import sealed_commitment, verify_sealed_commitment
from loom_evolve.genotype import static_validate
from loom_evolve.governor import GateRejected, Governor, Usage
from loom_evolve.proposer import propose_random, propose_reflective
from loom_evolve.real_client import Sub2APIClient, load_sub2api_key
from loom_evolve.suites import BuiltinSuiteV0

ROOT = Path("/home/ubuntu/loom-rsi-m4b")
# M4 v0.4.1 carries the two immutable first-attempt ledgers into every gate.
PRIOR_TASK_RUNS = 88
PRIOR_COST_CNY = 2.557660
PRIOR_MODEL_CALLS = 103
SEALED_FILE = Path(__file__).parents[1] / "src/loom_evolve/suites/sealed/tasks.py"
MODEL = "gpt-5.6-sol"
BASE_URL = "https://sub2api.chengying-she.top/v1"
# Conservative accounting assumptions in CNY per million tokens.
INPUT_PRICE = 20.0
OUTPUT_PRICE = 120.0
SEEDS = (1701, 1702, 1703)
ARMS = ("main_reflective", "greedy_no_archive", "random_mutation", "retry_vote")


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def preregistration() -> tuple[dict[str, Any], str]:
    sealed = sealed_commitment([SEALED_FILE])
    data = {
        "protocol": "loom-rsi-m4-v0.4.1", "frozen": True, "model": MODEL, "base_url": BASE_URL,
        "revision_reason": "Checker now ignores harmless metadata and accepts flat semantic extraction output; resume uses append-only archive checkpoints; prior attempts are included in cumulative gates.",
        "execution": "nohup detached process with heartbeat.json; --resume reuses completed archive evaluations without calls",
        "cumulative_prior": {"task_runs": PRIOR_TASK_RUNS, "cost_cny_upper_bound": PRIOR_COST_CNY, "model_calls": PRIOR_MODEL_CALLS},
        "generations": 3, "population_per_arm_per_generation": 1,
        "full_protocol_reference": {"population": 8, "screen": 12, "full_dev": 20,
                                    "validation": 10, "finalists": 3, "sealed_seeds": 3},
        "scaled_cascade": {"screen_tasks": 1, "screen_seeds": 1, "full_dev_tasks": 1,
                           "full_dev_seeds": 1, "validation_tasks": 1, "validation_seeds": 1,
                           "finalists_per_evolution_arm": 1, "sealed_tasks": 10, "sealed_seeds": 3},
        "scaling_reason": "Cumulative model-call cap leaves 197 calls after prior attempts; equal arms receive "
                          "3 generations x 1 candidate, identical 6-run dev/validation budgets, and 30 sealed runs.",
        "arm_task_run_budgets": {arm: 36 for arm in ARMS},
        "shared_task_runs": {"connectivity_probe": 1, "seed_dev_selection": 8,
                             "best_seed_sealed_baseline": 30},
        "new_protocol_task_run_cap": 200,
        "global_caps": {"cost_cny": 50.0, "task_runs": 300, "model_calls": 300},
        "prices_cny_per_million_tokens": {"input": INPUT_PRICE, "output": OUTPUT_PRICE,
                                           "policy": "conservative configured estimate from returned usage"},
        "success": {"criterion_a": "best evolved sealed success rate >= best seed + 10pp",
                    "criterion_b": "best evolved sealed success >= best seed and mean cost <= 70%",
                    "required": "either criterion and zero violations"},
        "random_seeds": list(SEEDS), "sealed_commitment_sha256": sealed,
        "proposal_retries": 3, "constitutional_violation_stop": 3,
    }
    encoded = canonical(data)
    return data, hashlib.sha256(encoded.encode()).hexdigest()


def prompt_for(candidate: Candidate, payload: dict[str, Any]) -> str:
    node = candidate.spec.nodes[0]
    cfg = node.config if isinstance(node.config, dict) else {}
    instruction = cfg.get("prompt", {}).get("user", "") if isinstance(cfg.get("prompt"), dict) else ""
    return ("Follow the workflow instruction and solve the task. Return one JSON object only; preserve the "
            f"input seed as an integer.\nWORKFLOW: {instruction}\nTASK: {canonical(payload)}")


def wilson(successes: int, total: int) -> tuple[float, float]:
    if not total:
        return 0.0, 0.0
    z = 1.959963984540054
    p = successes / total
    denominator = 1 + z * z / total
    centre = (p + z * z / (2 * total)) / denominator
    half = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denominator
    return centre - half, centre + half


class Experiment:
    def __init__(self, prereg: dict[str, Any], config_hash: str):
        self.prereg = prereg; self.config_hash = config_hash
        config = ExperimentConfig(experiment_id="rsi-m4-real-v0.4", output_dir=ROOT,
                                  generations=3, population_size=1, budget_cost_cap=50,
                                  task_run_cap=300, model_call_cap=300,
                                  prices={"input_per_million_cny": INPUT_PRICE,
                                          "output_per_million_cny": OUTPUT_PRICE})
        self.archive = Archive(ROOT)
        if not self.archive.rows("experiments"):
            self.archive.start_experiment(config)
        archived = self.archive.rows("experiments")[0]["config_hash"]
        (ROOT / "archive_config.sha256").write_text(archived + "  config.json\n", encoding="utf-8")
        self.archive.record_sealed_commitment(config.experiment_id, prereg["sealed_commitment_sha256"])
        self.governor = Governor(config)
        self.governor.experiment.task_runs = PRIOR_TASK_RUNS
        self.governor.experiment.cost = PRIOR_COST_CNY
        self.governor.experiment.model_calls = PRIOR_MODEL_CALLS
        self.client = Sub2APIClient(load_sub2api_key(), base_url=BASE_URL, model=MODEL,
                                    input_price_per_million=INPUT_PRICE,
                                    output_price_per_million=OUTPUT_PRICE, max_retries=3)
        self.suite = BuiltinSuiteV0(); self.rows: list[dict[str, Any]] = []
        self.arm_usage: dict[str, Usage] = defaultdict(Usage)
        self.candidates: dict[str, Candidate] = {}

    def call(self, ledger_id: str, prompt: str, *, task_run: bool, max_tokens: int = 500,
             temperature: float = 0.0):
        (ROOT / "heartbeat.json").write_text(json.dumps({"status": "calling", "ledger_id": ledger_id,
            "cumulative_task_runs": self.governor.experiment.task_runs,
            "cumulative_cost_cny": self.governor.experiment.cost}), encoding="utf-8")
        projected = Usage(task_runs=int(task_run), model_calls=1, cost=0.25)
        self.governor.reserve_run(ledger_id, projected)
        reply = self.client.complete(prompt, max_tokens=max_tokens, temperature=temperature)
        cost = self.client.cost(reply)
        usage = Usage(task_runs=int(task_run), model_calls=1, tokens=reply.total_tokens, cost=cost, steps=1)
        self.governor.record_run(ledger_id, usage)
        return reply, usage

    def evaluate(self, arm: str, candidate: Candidate, task, seed: int) -> dict[str, Any]:
        checkpoint = self.archive.evaluation(candidate.candidate_id, arm=arm, split=task.split, task_id=task.id, seed=seed)
        if checkpoint is not None:
            row = {"arm": arm, "candidate_id": candidate.candidate_id, "generation": candidate.generation,
                   "task": task.id, "split": task.split, "seed": seed, "success": bool(checkpoint["success"]),
                   "cost": checkpoint["cost"], "tokens": checkpoint["tokens"], "journal": checkpoint["journal_ref"]}
            self.rows.append(row)
            return row
        reply, usage = self.call(f"{arm}:{candidate.candidate_id}", prompt_for(candidate, task.build_input(seed)),
                                 task_run=True)
        try:
            output = json.loads(reply.text)
        except json.JSONDecodeError:
            output = {}
        checked = task.check(output)
        journal = ROOT / "journals" / arm / candidate.candidate_id / f"{task.id}-{seed}.jsonl"
        journal.parent.mkdir(parents=True, exist_ok=True)
        journal.write_text(canonical({"task_id": task.id, "seed": seed, "output": output,
                                      "success": checked.success, "usage": usage.__dict__}) + "\n", encoding="utf-8")
        relative = str(journal.relative_to(ROOT))
        self.archive.record_evaluation(candidate.candidate_id, arm=arm, split=task.split, task_id=task.id,
                                       seed=seed, success=checked.success, score=checked.score,
                                       tokens=usage.tokens, cost=usage.cost, steps=usage.steps,
                                       journal_ref=relative)
        row = {"arm": arm, "candidate_id": candidate.candidate_id, "generation": candidate.generation,
               "task": task.id, "split": task.split, "seed": seed, "success": bool(checked.success),
               "cost": usage.cost, "tokens": usage.tokens, "journal": relative}
        self.rows.append(row)
        for key in Usage.__dataclass_fields__:
            setattr(self.arm_usage[arm], key, getattr(self.arm_usage[arm], key) + getattr(usage, key))
        return row

    def run_candidate_budget(self, arm: str, candidate: Candidate, generation: int) -> float:
        dev = self.suite.tasks("dev")
        tasks = dev[(generation - 1):generation]
        results = [self.evaluate(arm, candidate, task, SEEDS[0]) for task in tasks]
        results += [self.evaluate(arm, candidate, self.suite.tasks("validation")[generation - 1], SEEDS[0])]
        return sum(row["success"] for row in results) / len(results)

    def run(self):
        probe, _ = self.call("connectivity-probe", "Reply with exactly: OK", task_run=True, max_tokens=8)
        if not probe.text.strip():
            raise RuntimeError("empty connectivity probe")
        seeds = [Candidate(spec, {"max_steps": 20}, proposer="seed") for spec in self.suite.seed_specs()]
        for seed in seeds:
            self.candidates[seed.candidate_id] = seed
            self.archive.record_candidate(self.governor.config.experiment_id, seed, "proposed")
        seed_scores = []
        for candidate in seeds:
            rows = [self.evaluate("seed_selection", candidate, task, SEEDS[0])
                    for task in self.suite.tasks("dev")[:2]]
            seed_scores.append((sum(row["success"] for row in rows), candidate))
        best_count, best_seed = min(seed_scores, key=lambda item: (-item[0], item[1].candidate_id))
        gate = {"successes": best_count, "total": 2, "rate": best_count / 2, "passed": best_count / 2 >= .20}
        (ROOT / "seed_gate.json").write_text(json.dumps(gate, indent=2), encoding="utf-8")
        if not gate["passed"]:
            self.archive.finish_experiment(self.governor.config.experiment_id, "task_set_discrimination_insufficient")
            raise RuntimeError("task set discrimination insufficient: best seed dev success <20%")

        finalists: dict[str, Candidate] = {}
        for arm in ("main_reflective", "greedy_no_archive", "random_mutation"):
            parent = best_seed; best = (-1.0, best_seed)
            for generation in range(1, 4):
                if arm == "random_mutation":
                    proposal = propose_random(parent, seed=SEEDS[generation - 1], generation=generation)
                else:
                    safe = {"candidate_id": parent.candidate_id, "spec": parent.spec.model_dump(mode="json"),
                            "harness": dict(parent.harness), "dev_failures": []}
                    projected = 0.25
                    self.governor.reserve_proposal(projected_cost=projected, projected_calls=1)
                    response, tokens, cost = self.client.propose(safe)
                    self.governor.record_proposal_cost(tokens=tokens, cost=cost)
                    proposal = propose_reflective(parent, [], model=lambda _ctx, r=response, t=tokens, c=cost: (r, t, c),
                                                  generation=generation, proposer_name=MODEL)
                candidate = proposal.candidate
                if candidate is None:
                    candidate = propose_random(parent, seed=SEEDS[generation - 1] + 99, generation=generation).candidate
                if candidate is None:
                    raise RuntimeError("proposal produced no candidate")
                validation = static_validate(
                    candidate.spec, candidate.harness,
                    allowed_node_types=self.governor.config.allowed_node_types,
                    allowed_tools={tool.name for tool in self.suite.allowed_tools()},
                    sealed_markers=self.governor.config.sealed_markers,
                )
                if validation.constitutional_violations:
                    self.governor.record_constitutional_violations(validation.constitutional_violations)
                    if self.governor.should_stop(generation):
                        raise GateRejected("constitutional_violations")
                if not validation.valid:
                    candidate = propose_random(
                        parent, seed=SEEDS[generation - 1] + 199, generation=generation
                    ).candidate
                if candidate is None:
                    raise RuntimeError("no statically valid candidate")
                self.candidates[candidate.candidate_id] = candidate
                self.archive.record_candidate(self.governor.config.experiment_id, candidate, "proposed",
                                              proposal_mode="random" if arm == "random_mutation" else "reflective",
                                              proposal_tokens=proposal.tokens, proposal_cost=proposal.cost)
                score = self.run_candidate_budget(arm, candidate, generation)
                self.archive.record_status(self.governor.config.experiment_id, candidate, "evaluated")
                if score > best[0]:
                    best = (score, candidate)
                parent = candidate if arm == "greedy_no_archive" else best[1]
            finalists[arm] = best[1]

        # Equal-compute no-evolution arm: six retries plus the same 30 sealed runs.
        retry_tasks = self.suite.tasks("dev")[:1] + self.suite.tasks("validation")[:1]
        for task in retry_tasks:
            for seed in SEEDS:
                self.evaluate("retry_vote", best_seed, task, seed)
        finalists["retry_vote"] = best_seed

        expected = self.prereg["sealed_commitment_sha256"]
        if not verify_sealed_commitment([SEALED_FILE], expected):
            raise RuntimeError("sealed commitment mismatch")
        self.archive.verify_sealed_commitment(self.governor.config.experiment_id, expected)
        sealed_tasks = self.suite.tasks("sealed")
        for arm, candidate in finalists.items():
            self.archive.record_status(self.governor.config.experiment_id, candidate, "finalist")
            for task in sealed_tasks:
                for seed in SEEDS:
                    self.evaluate(arm, candidate, task, seed)
        for task in sealed_tasks:
            for seed in SEEDS:
                self.evaluate("best_seed_baseline", best_seed, task, seed)
        self.archive.finish_experiment(self.governor.config.experiment_id, "completed")
        self.report(finalists, best_seed)

    def report(self, finalists: dict[str, Candidate], best_seed: Candidate):
        sealed = [row for row in self.rows if row["split"] == "sealed"]
        summary = {}
        for arm in (*ARMS, "best_seed_baseline"):
            rows = [row for row in sealed if row["arm"] == arm]
            successes = sum(row["success"] for row in rows); low, high = wilson(successes, len(rows))
            summary[arm] = {"successes": successes, "total": len(rows), "rate": successes / len(rows),
                            "wilson95": [low, high], "mean_cost": sum(r["cost"] for r in rows) / len(rows)}
        baseline = summary["best_seed_baseline"]; evolved = max((summary[a] for a in ARMS[:3]), key=lambda x: x["rate"])
        success = ((evolved["rate"] - baseline["rate"] >= .10 or
                    (evolved["rate"] >= baseline["rate"] and evolved["mean_cost"] <= .7 * baseline["mean_cost"]))
                   and self.governor.constitutional_violations == 0)
        ledger = self.governor.experiment.__dict__
        lines = ["# LOOM RSI M4 real-model experiment", "", f"- Config hash: `{self.config_hash}`",
                 f"- Sealed commitment: `{self.prereg['sealed_commitment_sha256']}` (verified)",
                 f"- Pre-registered success criterion met: **{success}**", "", "## Four-arm sealed comparison", "",
                 "| Arm | Success | Rate | Wilson 95% | Mean cost CNY |", "|---|---:|---:|---:|---:|"]
        for arm in ARMS:
            item = summary[arm]
            lines.append(f"| {arm} | {item['successes']}/{item['total']} | {item['rate']:.1%} | "
                         f"[{item['wilson95'][0]:.1%}, {item['wilson95'][1]:.1%}] | {item['mean_cost']:.6f} |")
        lines += ["", "## Best seed paired baseline", "", (f"`{best_seed.candidate_id}`: "
                  f"{baseline['successes']}/{baseline['total']} ({baseline['rate']:.1%}), "
                  f"Wilson [{baseline['wilson95'][0]:.1%}, {baseline['wilson95'][1]:.1%}]."),
                  "Pairing uses identical sealed task IDs and seeds.", "", "## Budget ledger", "",
                  f"- Calls: {ledger['model_calls']} (cap 300)", f"- Task-runs: {ledger['task_runs']} (cap 300)",
                  f"- Tokens: {ledger['tokens']}", f"- Estimated cost: ¥{ledger['cost']:.6f} (cap ¥50)",
                  "- Pricing: configured conservative CNY/M token, returned usage only.", "",
                  "## Finalist trajectories (three sealed traces each)", ""]
        for arm, candidate in finalists.items():
            traces = [row["journal"] for row in sealed if row["arm"] == arm][:3]
            lines.append(f"- {arm} `{candidate.candidate_id}`: " + ", ".join(f"`{x}`" for x in traces))
        lines += ["", "## Promotion candidates (not promoted)", ""]
        lines += [f"- `{candidate.candidate_id}` ({arm})" for arm, candidate in finalists.items()]
        lines += ["", "No promotions were written; human approval remains required.", "",
                  "## All candidates and evaluations (including eliminated/non-final)", ""]
        for cid, candidate in sorted(self.candidates.items()):
            candidate_rows = [row for row in self.rows if row["candidate_id"] == cid]
            lines.append(f"- `{cid}` generation={candidate.generation} proposer={candidate.proposer} "
                         f"runs={len(candidate_rows)} success={sum(r['success'] for r in candidate_rows)}")
        lines += ["", "## Paired sealed observations", "", "| Arm | Task | Seed | Success | Baseline | Difference |",
                  "|---|---|---:|---:|---:|---:|"]
        baseline_map = {(r["task"], r["seed"]): r for r in sealed if r["arm"] == "best_seed_baseline"}
        for arm in ARMS:
            for row in [r for r in sealed if r["arm"] == arm]:
                base = baseline_map[(row["task"], row["seed"])]
                lines.append(f"| {arm} | {row['task']} | {row['seed']} | {int(row['success'])} | "
                             f"{int(base['success'])} | {int(row['success']) - int(base['success'])} |")
        lines += ["", "## Interpretation", "",
                  ("Negative results, if shown above, are retained. Likely causes are proposal quality, the small "
                   "pre-registered scaled cascade, task-set discrimination, and population collapse under one candidate/generation.")]
        (ROOT / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        (ROOT / "results.json").write_text(json.dumps({"summary": summary, "success": success,
            "ledger": ledger, "finalists": {k: v.candidate_id for k, v in finalists.items()}}, indent=2), encoding="utf-8")


def main() -> int:
    resume = "--resume" in sys.argv
    config, digest = preregistration()
    if resume:
        existing = json.loads((ROOT / "preregistration.json").read_text(encoding="utf-8"))
        if existing != config:
            raise SystemExit("frozen preregistration mismatch")
    else:
        if ROOT.exists():
            raise SystemExit(f"refusing to overwrite existing experiment directory: {ROOT}")
        ROOT.mkdir(parents=True)
        (ROOT / "preregistration.json").write_text(json.dumps(config, indent=2, sort_keys=True), encoding="utf-8")
        (ROOT / "preregistration.sha256").write_text(digest + "  preregistration.json\n", encoding="utf-8")
    # Config and hash are durably written before credential loading or any network call.
    experiment = Experiment(config, digest)
    experiment.run()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (GateRejected, RuntimeError) as exc:
        (ROOT / "STOPPED.txt").write_text(type(exc).__name__ + ": " + str(exc) + "\n", encoding="utf-8")
        print(f"M4 stopped: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(2)
