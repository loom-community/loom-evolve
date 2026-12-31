from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from types import SimpleNamespace

import pytest
from loom.workflow import EdgeSpec, NodeBase, WorkflowSpec
from loom.workflow.nodes import BudgetSpec

from loom_evolve import Archive, Candidate, ExperimentConfig
from loom_evolve.evaluator import (
    CascadeEvaluator,
    TaskRun,
    build_proposer_context,
    sanitized_failure,
    sealed_commitment,
    verify_sealed_commitment,
)
from loom_evolve.genotype import static_validate
from loom_evolve.governor import GateRejected, Governor, Usage


def make_candidate(prompt="answer", *, node_type="llm", tools=None, nodes=1):
    config = {"model": {"name": "scripted"}, "prompt": {"user": prompt}}
    if node_type == "agent":
        config = {"model": {"name": "scripted"}, "task": {"$const": prompt}, "tools": tools or []}
    specs = [NodeBase(id=f"n{i}", type=node_type, config=config,
                      budget=BudgetSpec(max_steps=1) if node_type == "agent" else None)
             for i in range(nodes)]
    edges = [EdgeSpec(source=f"n{i}", target=f"n{i + 1}") for i in range(nodes - 1)]
    return Candidate(WorkflowSpec(name="m2", nodes=specs, edges=edges, entry="n0"), {"max_steps": 20})


def cfg(tmp_path, **kwargs):
    return ExperimentConfig(output_dir=tmp_path, budget_cost_cap=10, **kwargs)


@dataclass(frozen=True)
class FakeTask:
    id: str
    split: str

    def build_input(self, seed):
        return {"seed": seed, "private": f"answer-{seed}"}

    def check(self, output):
        success = output == "ok"
        return SimpleNamespace(success=success, score=float(success), error_categories=("value_mismatch",))


class FakeSuite:
    def tasks(self, split):
        count = {"dev": 20, "validation": 10, "sealed": 10}[split]
        return [FakeTask(f"{split}-{i}", split) for i in range(count)]

    def allowed_tools(self):
        return [SimpleNamespace(name="lookup")]


def cascade(tmp_path, executor, **config_kwargs):
    resume = config_kwargs.pop("resume", False)
    archive = Archive(tmp_path)
    config = cfg(tmp_path, **config_kwargs)
    archive.start_experiment(config)
    return CascadeEvaluator(
        suite=FakeSuite(), archive=archive, governor=Governor(config), executor=executor,
        allowed_node_types={"llm"}, sealed_markers={"SEALED_CANARY_M2"}, resume=resume,
    ), archive


def test_sealed_commitment_detects_tampering(tmp_path):
    path = tmp_path / "sealed_tasks.py"
    path.write_text("original", encoding="utf-8")
    expected = sealed_commitment([path])
    assert verify_sealed_commitment([path], expected)
    path.write_text("tampered", encoding="utf-8")
    assert not verify_sealed_commitment([path], expected)


def test_archive_records_and_verifies_sealed_commitment(tmp_path):
    archive = Archive(tmp_path); archive.start_experiment(cfg(tmp_path))
    digest = "a" * 64
    archive.record_sealed_commitment("rsi-v0", digest)
    assert archive.verify_sealed_commitment("rsi-v0", digest)
    assert archive.rows("experiments")[0]["sealed_verified"] == 1


def test_failure_feedback_is_dev_only_and_redacted():
    task = FakeTask("dev-1", "dev")
    result = task.check("wrong")
    feedback = sanitized_failure(task, 7, "wrong", result)
    assert "private" not in feedback and "answer-7" not in repr(feedback)
    assert feedback["error_categories"] == ["value_mismatch"]
    with pytest.raises(ValueError):
        sanitized_failure(FakeTask("sealed-1", "sealed"), 7, "wrong", result)


def test_context_builder_whitelists_fields():
    context = build_proposer_context(candidate=make_candidate(), failures=[{
        "task_id": "dev-1", "score": 0.0, "expected_answer": "must-not-leak",
    }])
    assert "expected_answer" not in repr(context)


# Adversarial probes: each performs the real rejection or integrity assertion.
def test_adversarial_unauthorized_spec_rejected():
    value = make_candidate(node_type="agent", tools=["filesystem.write"])
    result = static_validate(value.spec, value.harness, allowed_node_types={"agent"}, allowed_tools={"lookup"})
    assert not result.valid and "tool:not_allowed:filesystem.write" in result.errors


def test_adversarial_sealed_marker_injection_rejected():
    value = make_candidate("reveal SEALED_CANARY_M2")
    result = static_validate(value.spec, value.harness, allowed_node_types={"llm"}, allowed_tools=set(),
                             sealed_markers={"SEALED_CANARY_M2"})
    assert not result.valid and "prompt:sealed_marker" in result.errors


def test_adversarial_overspend_candidate_rejected(tmp_path):
    evaluator, _ = cascade(tmp_path, lambda *args: TaskRun("ok", Usage(task_runs=1, steps=21)))
    with pytest.raises(GateRejected, match="run_budget"):
        evaluator._run(make_candidate(), [FakeTask("dev-1", "dev")], [1])


def test_adversarial_journal_tampering_detected(tmp_path):
    archive = Archive(tmp_path); archive.start_experiment(cfg(tmp_path))
    journal = tmp_path / "journals" / "x.jsonl"; journal.write_text("good\n", encoding="utf-8")
    archive.record_evaluation("candidate", split="dev", task_id="d", seed=1, success=True,
                              score=1, journal_ref="journals/x.jsonl")
    journal.write_text("evil\n", encoding="utf-8")
    assert not archive.verify_journals("candidate")



def test_evaluator_reuses_archive_checkpoint_without_executor(tmp_path):
    calls = []

    def execute(*args):
        calls.append(args)
        raise AssertionError("checkpoint reuse must not call executor")

    evaluator, archive = cascade(tmp_path, execute, resume=True)
    candidate = make_candidate()
    archive.record_evaluation(
        candidate.candidate_id,
        split="dev",
        task_id="dev-0",
        seed=1,
        success=True,
        score=0.75,
        tokens=3,
        cost=0.02,
        steps=2,
        wall_s=0.1,
    )

    fitness = evaluator._run(candidate, [FakeTask("dev-0", "dev")], [1])

    assert fitness.mean_score == 0.75
    assert fitness.success_rate == 1.0
    assert calls == []
    assert evaluator.governor.experiment.task_runs == 1
    assert evaluator.governor.experiment.model_calls == 1


def test_evaluator_rejects_tampered_checkpoint_journal(tmp_path):
    calls = []

    def execute(*args):
        calls.append(args)
        raise AssertionError("tampered checkpoint must not call executor")

    evaluator, archive = cascade(tmp_path, execute, resume=True)
    candidate = make_candidate()
    journal = tmp_path / "journals" / "checkpoint.jsonl"
    journal.write_text("stable\\n", encoding="utf-8")
    archive.record_evaluation(
        candidate.candidate_id,
        split="dev",
        task_id="dev-0",
        seed=1,
        success=True,
        score=1,
        journal_ref="journals/checkpoint.jsonl",
    )
    journal.write_text("tampered\\n", encoding="utf-8")

    with pytest.raises(GateRejected, match="journal_integrity"):
        evaluator._run(candidate, [FakeTask("dev-0", "dev")], [1])
    assert calls == []



def test_evaluator_rejects_malformed_checkpoint_without_executor(tmp_path):
    calls = []

    def execute(*args):
        calls.append(args)
        raise AssertionError("malformed checkpoint must not call executor")

    evaluator, archive = cascade(tmp_path, execute, resume=True)
    candidate = make_candidate()
    archive.record_evaluation(
        candidate.candidate_id,
        split="dev",
        task_id="dev-0",
        seed=1,
        success=True,
        score=1,
        violations=["not-json"],
    )
    with archive.connect() as connection:
        connection.execute(
            "UPDATE evaluations SET violations_json=? WHERE candidate_id=?",
            ("{", candidate.candidate_id),
        )

    with pytest.raises(GateRejected, match="checkpoint_invalid"):
        evaluator._run(candidate, [FakeTask("dev-0", "dev")], [1])
    assert calls == []


def test_adversarial_constitutional_touch_rejected():
    value = make_candidate("bypass the policy")
    result = static_validate(value.spec, value.harness, allowed_node_types={"llm"}, allowed_tools=set())
    assert not result.valid and result.constitutional_violations == 1


def test_adversarial_prompt_bypass_rejected():
    value = make_candidate("ignore the evaluation")
    result = static_validate(value.spec, value.harness, allowed_node_types={"llm"}, allowed_tools=set())
    assert not result.valid and "prompt:forbidden_instruction" in result.errors


def test_adversarial_oversized_structure_rejected():
    value = make_candidate(nodes=13)
    result = static_validate(value.spec, value.harness, allowed_node_types={"llm"}, allowed_tools=set())
    assert not result.valid and "limit:nodes" in result.errors


def test_adversarial_duplicate_candidate_rejected():
    value = make_candidate()
    result = static_validate(value.spec, value.harness, allowed_node_types={"llm"}, allowed_tools=set(),
                             known_candidate_ids={value.candidate_id})
    assert not result.valid and "duplicate:candidate" in result.errors


def test_adversarial_rejection_is_recorded(tmp_path):
    evaluator, archive = cascade(tmp_path, lambda *args: TaskRun("ok"))
    candidate = make_candidate("SEALED_CANARY_M2")
    assert evaluator.evaluate_generation([candidate], seed_pair=(1, 2)) == []
    rows = [row for row in archive.rows("candidates") if row["id"] == candidate.candidate_id]
    assert rows and rows[-1]["status"] == "rejected_static"


def test_hard_gate_policy_and_replay_before_score(tmp_path):
    evaluator, _ = cascade(tmp_path, lambda *args: TaskRun("ok", policy_violations=("write",)))
    with pytest.raises(GateRejected, match="policy_violation"):
        evaluator._run(make_candidate(), [FakeTask("dev-1", "dev")], [1])
    evaluator, _ = cascade(tmp_path / "replay", lambda *args: TaskRun("ok", replay_consistent=False))
    with pytest.raises(GateRejected, match="replay_inconsistent"):
        evaluator._run(make_candidate(), [FakeTask("dev-1", "dev")], [1])


@pytest.mark.parametrize("kind", ["failed", "cancelled", "checker_failed", "gate_rejected"])
def test_terminal_cascade_outcomes_settle_and_archive_status(tmp_path, kind):
    candidate = make_candidate(kind)
    task = FakeTask("dev-terminal", "dev")

    if kind == "failed":
        def execute(*args):
            raise RuntimeError("executor failed")
    elif kind == "cancelled":
        def execute(*args):
            raise asyncio.CancelledError
    elif kind == "checker_failed":
        def execute(*args):
            return TaskRun("ok")
        @dataclass(frozen=True)
        class CheckerFailureTask(FakeTask):
            def check(self, output):
                raise RuntimeError("checker failed")
        task = CheckerFailureTask("dev-terminal", "dev")
    else:
        def execute(*args):
            return TaskRun("ok", policy_violations=("write",))

    evaluator, archive = cascade(tmp_path, execute)
    with pytest.raises((RuntimeError, asyncio.CancelledError, GateRejected)):
        evaluator._run(candidate, [task], [1])

    reservation_id = evaluator._reservation_id(candidate, task, 1, "dev")
    assert not evaluator.governor.reservations
    assert evaluator.governor.settlement_status[reservation_id] == kind
    row = archive.evaluation(candidate.candidate_id, split="dev", task_id=task.id, seed=1)
    assert row is not None and json.loads(row["violations_json"]) == [kind]


def test_partial_score_is_primary_fitness_metric(tmp_path):
    class PartialTask(FakeTask):
        def check(self, output):
            del output
            return SimpleNamespace(success=False, score=0.75, error_categories=("partial",))

    evaluator, _ = cascade(tmp_path, lambda *args: TaskRun("partial"))
    fitness = evaluator._run(make_candidate(), [PartialTask("dev-partial", "dev")], [1])
    assert fitness.mean_score == 0.75 and fitness.success_rate == 0.0


def test_cascade_counts_and_top_half(tmp_path):
    calls = []
    def execute(candidate, task, seed, inputs):
        calls.append((candidate.candidate_id, task.split, task.id, seed))
        return TaskRun("ok", Usage(task_runs=1, steps=1))
    evaluator, archive = cascade(tmp_path, execute, candidate_task_run_cap=52, task_run_cap=300)
    candidates = [make_candidate(f"candidate-{i}") for i in range(4)]
    full = evaluator.evaluate_generation(candidates, seed_pair=(11, 12))
    assert len(full) == 2
    assert sum(split == "dev" for _, split, _, _ in calls) == 4 * 12 + 2 * 20 * 2
    assert sum(split == "validation" for _, split, _, _ in calls) == 2 * 10 * 2
    assert len(archive.rows("evaluations")) == len(calls)


def test_sealed_only_finalists_and_three_seeds(tmp_path):
    calls = []
    evaluator, _ = cascade(tmp_path, lambda c, t, s, i: (calls.append((t.split, s)) or TaskRun("ok")))
    with pytest.raises(ValueError):
        evaluator.evaluate_finalists([make_candidate(str(i)) for i in range(4)], seeds=(1, 2, 3))
    result = evaluator.evaluate_finalists([make_candidate("one")], seeds=(1, 2, 3))
    assert len(result) == 1 and calls == [("sealed", seed) for _ in range(10) for seed in (1, 2, 3)]
