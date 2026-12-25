"""External baseline: Claude Code CLI on the same RSI dev tasks (seed 1701).

Morphology note: Claude Code is a full coding agent; it cannot call the RSI
tool simulator, so tool_workflow is scored on final expected fields only and
marked not-comparable for journal legality. Extraction/code_repair use the
same checker as calibration. Model backend is whatever the local claude CLI
is configured with (CCR gateway); recorded, not assumed identical.
"""
from __future__ import annotations

import json
import re
import subprocess
import time
from pathlib import Path

from loom_evolve.suites import BuiltinSuiteV1
from loom_evolve.suites.tasks import BuiltinTask

SEED = 1701
ROOT = Path("evidence/claude-code-baseline")
PER_CATEGORY = 5


def extract_json(text: str):
    text = re.sub(r"```(?:json)?", "", text)
    start = text.find("{")
    if start < 0:
        return None
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(text[start : i + 1])
                except json.JSONDecodeError:
                    return None
    return None


def score(task: BuiltinTask, output) -> tuple[bool, float, list[str]]:
    if not isinstance(output, dict):
        return False, 0.0, ["no_json_output"]
    output = {**output, "seed": SEED}
    if task.category == "tool_workflow":
        expected = task.expected(SEED)
        answer = output.get("answer") if isinstance(output.get("answer"), dict) else output
        correct = sum(answer.get(k) == v for k, v in expected.items())
        return correct == len(expected), correct / len(expected), ["journal_not_comparable"]
    result = task.check(output)
    return result.success, result.score, list(result.error_categories)


def main() -> None:
    suite = BuiltinSuiteV1()
    dev = suite.tasks("dev")
    picked: list[BuiltinTask] = []
    for category in ("extraction", "tool_workflow", "code_repair"):
        picked += [t for t in dev if t.category == category][:PER_CATEGORY]
    ROOT.mkdir(parents=True, exist_ok=True)
    rows = []
    for task in picked:
        payload = task.build_input(SEED)
        prompt = (
            "Solve this task. Reply with ONLY a JSON object, no prose. "
            "For extraction return the fields; for tool_workflow return the final "
            "order/customer/discount fields you can determine; for code_repair return "
            '{"patch": "<unified diff against solution.py>"}.\n'
            + json.dumps(payload, ensure_ascii=False)
        )
        start = time.monotonic()
        try:
            proc = subprocess.run(
                ["claude", "-p", "--dangerously-skip-permissions", prompt],
                check=False, capture_output=True, text=True, timeout=240, cwd="/tmp",
            )
            text, rc = proc.stdout, proc.returncode
        except subprocess.TimeoutExpired:
            text, rc = "", -1
        wall = round(time.monotonic() - start, 1)
        success, value, errors = score(task, extract_json(text))
        row = {"task": task.id, "category": task.category, "success": success,
               "score": round(value, 4), "wall_s": wall, "rc": rc, "errors": errors[:5]}
        rows.append(row)
        print(row, flush=True)
    summary = {}
    for category in ("extraction", "tool_workflow", "code_repair"):
        subset = [r for r in rows if r["category"] == category]
        summary[category] = {
            "success": f"{sum(r['success'] for r in subset)}/{len(subset)}",
            "mean_score": round(sum(r["score"] for r in subset) / len(subset), 4),
            "mean_wall_s": round(sum(r["wall_s"] for r in subset) / len(subset), 1),
        }
    summary["overall"] = {
        "success": f"{sum(r['success'] for r in rows)}/{len(rows)}",
        "mean_score": round(sum(r["score"] for r in rows) / len(rows), 4),
    }
    (ROOT / "rows.json").write_text(json.dumps(rows, indent=2) + "\n")
    (ROOT / "summary.json").write_text(json.dumps(
        {"agent": "claude-code-cli", "seed": SEED, "split": "dev",
         "per_category": PER_CATEGORY, "summary": summary,
         "notes": "tool_workflow scored on final fields only; journal legality not comparable. "
                  "Model backend = local claude CLI configuration, not locked to gpt-5.6-sol."},
        indent=2) + "\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
