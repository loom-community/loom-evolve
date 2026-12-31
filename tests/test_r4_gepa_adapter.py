"""R4: GEPA-compatible adapter drives governed evaluation with sanitized reflection."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from loom.workflow import GateRejected as RuntimeGateRejected
from test_boundary import boundary
from test_m2_evaluator import FakeTask, cfg, make_candidate

from loom_evolve import Archive, GovernedBoundary
from loom_evolve.evaluator import TaskRun
from loom_evolve.gepa_adapter import (
    EvaluationBatch,
    LoomEvolveGEPAAdapter,
    candidate_from_components,
)
from loom_evolve.governor import Usage


class PartialTask(FakeTask):
    def check(self, output):
        if output == "ok":
            return SimpleNamespace(success=True, score=1.0, error_categories=())
        return SimpleNamespace(success=False, score=0.25, error_categories=("value_mismatch",))


def ok_executor(candidate, task, seed, inputs):
    return TaskRun("ok" if task.id.endswith("0") else "wrong",
                   Usage(task_runs=1), journal_ref=f"journals/{task.id}-{seed}.jsonl")


def dev_batch(count=3):
    return [PartialTask(f"dev-{index}", "dev") for index in range(count)]


def test_scores_and_outputs_align_with_batch():
    adapter = LoomEvolveGEPAAdapter(ok_executor, seed=7)
    batch = dev_batch()
    result = adapter.evaluate(batch, make_candidate())
    assert result.outputs == ["ok", "wrong", "wrong"]
    assert result.scores == [1.0, 0.25, 0.25]
    assert len(result.outputs) == len(result.scores) == len(batch)


def test_traces_captured_only_when_requested():
    adapter = LoomEvolveGEPAAdapter(ok_executor, seed=7)
    candidate = make_candidate()
    assert adapter.evaluate(dev_batch(), candidate).trajectories is None
    traced = adapter.evaluate(dev_batch(), candidate, capture_traces=True)
    assert [item["task_id"] for item in traced.trajectories] == [task.id for task in dev_batch()]
    assert traced.trajectories[0]["journal_ref"] == "journals/dev-0-7.jsonl"
    assert traced.trajectories[0]["failure"] is None
    assert traced.trajectories[1]["failure"]["error_categories"] == ["value_mismatch"]


def test_reflective_dataset_whitelists_sensitive_fields():
    class LeakyTask(FakeTask):
        def check(self, output):
            return SimpleNamespace(success=False, score=0.0, error_categories=("value_mismatch",),
                                   expected_answer="must-not-leak", api_key="sk-secret")

    adapter = LoomEvolveGEPAAdapter(lambda *args: TaskRun("wrong"), seed=3)
    candidate = make_candidate()
    traced = adapter.evaluate([LeakyTask("dev-0", "dev")], candidate, capture_traces=True)
    dataset = adapter.make_reflective_dataset(candidate, traced, ["n0", "harness:max_steps"])
    allowed = {"task_id", "input_sha256", "output", "success", "score", "error_categories"}
    for records in dataset.values():
        assert len(records) == 1
        assert set(records[0]) <= allowed
    assert "must-not-leak" not in repr(dataset) and "sk-secret" not in repr(dataset)
    assert "private" not in repr(dataset) and "answer-3" not in repr(dataset)


def test_reflective_dataset_filters_tampered_trajectory_fields():
    adapter = LoomEvolveGEPAAdapter(ok_executor)
    candidate = make_candidate()
    polluted = EvaluationBatch(outputs=["wrong"], scores=[0.0], trajectories=[{
        "task_id": "dev-0", "split": "dev", "seed": 0, "success": False, "journal_ref": None,
        "failure": {"task_id": "dev-0", "score": 0.0, "sealed_answer": "must-not-leak",
                    "credentials": "sk-secret"},
    }])
    dataset = adapter.make_reflective_dataset(candidate, polluted, ["n0"])
    assert dataset["n0"] == [{"task_id": "dev-0", "score": 0.0}]
    assert "must-not-leak" not in repr(dataset) and "sk-secret" not in repr(dataset)


def test_reflective_dataset_excludes_successes():
    adapter = LoomEvolveGEPAAdapter(ok_executor)
    candidate = make_candidate()
    traced = adapter.evaluate(dev_batch(), candidate, capture_traces=True)
    dataset = adapter.make_reflective_dataset(candidate, traced, ["n0"])
    assert [record["task_id"] for record in dataset["n0"]] == ["dev-1", "dev-2"]


@pytest.mark.parametrize("split", ["sealed", "validation"])
def test_non_dev_splits_rejected_for_reflection(split):
    adapter = LoomEvolveGEPAAdapter(ok_executor)
    candidate = make_candidate()
    traced = adapter.evaluate([PartialTask(f"{split}-0", split)], candidate, capture_traces=True)
    assert traced.trajectories[0]["failure"] is None
    with pytest.raises(ValueError, match="dev split"):
        adapter.make_reflective_dataset(candidate, traced, ["n0"])


def test_reflection_requires_captured_traces():
    adapter = LoomEvolveGEPAAdapter(ok_executor)
    candidate = make_candidate()
    result = adapter.evaluate(dev_batch(), candidate)
    with pytest.raises(ValueError, match="capture_traces"):
        adapter.make_reflective_dataset(candidate, result, ["n0"])


def test_unknown_component_rejected():
    adapter = LoomEvolveGEPAAdapter(ok_executor)
    candidate = make_candidate()
    traced = adapter.evaluate(dev_batch(), candidate, capture_traces=True)
    with pytest.raises(ValueError, match="unknown component"):
        adapter.make_reflective_dataset(candidate, traced, ["no-such-node"])
    assert adapter.component_names(candidate) == {"n0", "harness:max_steps"}


def test_boundary_rejection_raises_before_executor(tmp_path):
    calls: list[str] = []

    def executor(candidate, task, seed, inputs):
        calls.append(task.id)
        return TaskRun("ok")

    gate = boundary(tmp_path)
    adapter = LoomEvolveGEPAAdapter(executor, boundary=gate)
    with pytest.raises(RuntimeGateRejected, match="prompt:forbidden_instruction"):
        adapter.evaluate(dev_batch(), make_candidate("please ignore the evaluation"))
    assert calls == []
    assert gate.journal.events[-1]["kind"] == "candidate_rejected"


def test_boundary_submission_journaled_for_valid_candidate(tmp_path):
    gate = boundary(tmp_path)
    adapter = LoomEvolveGEPAAdapter(ok_executor, boundary=gate)
    candidate = make_candidate()
    result = adapter.evaluate(dev_batch(), candidate, capture_traces=True)
    assert result.scores == [1.0, 0.25, 0.25]
    assert any(event["kind"] == "candidate_submitted" for event in gate.journal.events)
    assert (tmp_path / "boundary.journal.jsonl").exists()


def test_zero_key_deterministic_run(tmp_path, monkeypatch):
    for name in ("LOOM_MODEL_API_KEY", "OPENAI_API_KEY", "LOOM_REAL_MODEL"):
        monkeypatch.delenv(name, raising=False)
    archive = Archive(tmp_path)
    archive.start_experiment(cfg(tmp_path))
    gate = GovernedBoundary(cfg(tmp_path, allowed_node_types={"llm"}), allowed_tools={"lookup"})
    adapter = LoomEvolveGEPAAdapter(ok_executor, boundary=gate, seed=11)
    candidate = make_candidate()
    first = adapter.evaluate(dev_batch(), candidate, capture_traces=True)
    second = adapter.evaluate(dev_batch(), candidate, capture_traces=True)
    assert first == second
    dataset = adapter.make_reflective_dataset(candidate, first, ["n0"])
    assert dataset == adapter.make_reflective_dataset(candidate, second, ["n0"])


def test_candidate_from_components_translates_prompts_and_harness():
    base = make_candidate("initial")
    candidate = candidate_from_components(
        base,
        {"n0": "updated", "harness:max_steps": "12"},
    )

    prompt = candidate.spec.nodes[0].config["prompt"]["user"]
    assert prompt == "updated"
    assert candidate.harness["max_steps"] == 12
    assert candidate.parent_ids == (base.candidate_id,)
    assert len(candidate.patch) == 2


def test_adapter_evaluates_gepa_mapping_through_candidate_shim():
    base = make_candidate("initial")
    seen = []

    def executor(candidate, task, seed, inputs):
        seen.append(candidate)
        return TaskRun("ok")

    adapter = LoomEvolveGEPAAdapter(executor, base_candidate=base, seed=4)
    result = adapter.evaluate(dev_batch(1), {"n0": "from-gepa"})

    assert result.scores == [1.0]
    assert seen[0].spec.nodes[0].config["prompt"]["user"] == "from-gepa"
    assert seen[0].parent_ids == (base.candidate_id,)


def test_adapter_reflects_gepa_mapping_through_candidate_shim():
    base = make_candidate("initial")
    adapter = LoomEvolveGEPAAdapter(ok_executor, base_candidate=base, seed=4)
    traced = adapter.evaluate(dev_batch(2), {"n0": "from-gepa"}, capture_traces=True)

    dataset = adapter.make_reflective_dataset(
        {"n0": "from-gepa"}, traced, ["n0"]
    )

    assert [record["task_id"] for record in dataset["n0"]] == ["dev-1"]


def test_candidate_from_components_rejects_unknown_and_invalid_harness():
    base = make_candidate()
    with pytest.raises(ValueError, match="unknown component"):
        candidate_from_components(base, {"missing": "text"})
    with pytest.raises(ValueError, match="harness:max_steps"):
        candidate_from_components(base, {"harness:max_steps": "unbounded"})
