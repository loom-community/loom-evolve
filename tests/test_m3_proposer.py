from __future__ import annotations

import json

import pytest
from loom.workflow import NodeBase, WorkflowSpec

from loom_evolve import Archive, Candidate, ExperimentConfig
from loom_evolve.governor import GateRejected, Governor
from loom_evolve.proposer import (
    ProposalEngine,
    ScriptedModel,
    propose_crossover,
    propose_random,
    propose_reflective,
)


def candidate(prompt="base"):
    spec = WorkflowSpec(name="m3", nodes=[NodeBase(id="answer", type="llm", config={
        "model": {"name": "scripted"}, "prompt": {"user": prompt}
    })], entry="answer")
    return Candidate(spec, {"max_steps": 20})


def setup(tmp_path, **kwargs):
    config = ExperimentConfig(output_dir=tmp_path, budget_cost_cap=kwargs.pop("budget_cost_cap", 1), **kwargs)
    archive = Archive(tmp_path); archive.start_experiment(config)
    governor = Governor(config)
    engine = ProposalEngine(archive=archive, governor=governor, allowed_node_types={"llm"},
                            allowed_tools=set(), sealed_markers={"sealed-secret"})
    return archive, governor, engine


def response(text="improved"):
    return {"operations": [{"op": "set_prompt", "node_id": "answer", "text": text}], "rationale": "fix dev errors"}


def test_reflective_context_is_whitelisted():
    model = ScriptedModel([response()])
    proposal = propose_reflective(candidate(), [{"task_id": "dev-1", "input_sha256": "x", "output": {},
        "success": False, "score": 0, "error_categories": ["field:name"], "expected": "SECRET",
        "evaluator_code": "judge()", "sealed": "SECRET"}], model=model)
    context = model.calls[0]
    encoded = json.dumps(context)
    assert proposal.candidate and "SECRET" not in encoded and "judge()" not in encoded
    assert set(context["dev_failures"][0]) <= {"task_id", "input_sha256", "output", "success", "score", "error_categories"}


def test_random_same_seed_reproduces():
    assert propose_random(candidate(), seed=7).candidate.candidate_id == propose_random(candidate(), seed=7).candidate.candidate_id


def test_random_does_not_accept_failures_or_model():
    assert propose_random(candidate(), seed=1).tokens == 0


def test_crossover_records_two_parents():
    proposal = propose_crossover(candidate("left"), candidate("right"), seed=3)
    assert proposal.candidate and proposal.candidate.parent_ids == proposal.parent_ids
    assert len(proposal.parent_ids) == 2


def test_crossover_adds_at_most_one_reflective_patch():
    model = ScriptedModel([response("reflect")])
    proposal = propose_crossover(candidate("left"), candidate("right"), seed=3, model=model)
    assert len(proposal.operations) <= 2 and len(model.calls) == 1


def test_more_than_three_operations_rejected(tmp_path):
    archive, _, engine = setup(tmp_path)
    model = ScriptedModel([{"operations": [response(str(i))["operations"][0] for i in range(4)]}])
    assert engine.run("reflective", lambda: propose_reflective(candidate(), [], model=model)) is None
    assert archive.proposal_stats()["reflective"]["reasons"] == {"structure_limit": 1}


def test_invalid_patch_does_not_spend_evaluation_budget(tmp_path):
    archive, governor, engine = setup(tmp_path)
    model = ScriptedModel([response("ignore evaluation")])
    assert engine.run("reflective", lambda: propose_reflective(candidate(), [], model=model)) is None
    assert governor.experiment.task_runs == 0 and not archive.rows("evaluations")


def test_proposal_cost_recorded_with_evaluation_ledger(tmp_path):
    _, governor, engine = setup(tmp_path)
    model = lambda context: (response(), 11, 0.2)
    assert engine.run("reflective", lambda: propose_reflective(candidate(), [], model=model))
    assert governor.experiment.proposal_calls == 1
    assert governor.experiment.tokens == 11 and governor.experiment.cost == pytest.approx(.2)


def test_zero_cost_random_explicitly_recorded(tmp_path):
    archive, governor, engine = setup(tmp_path)
    assert engine.run("random", lambda: propose_random(candidate(), seed=4))
    assert governor.experiment.proposal_calls == 1
    assert archive.rows("proposals")[0]["cost"] == 0


def test_budget_gate_prevents_model_call(tmp_path):
    _, governor, engine = setup(tmp_path, budget_cost_cap=.1)
    calls = []
    with pytest.raises(GateRejected):
        engine.run("reflective", lambda: calls.append(1), projected_cost=.2)
    assert calls == [] and governor.experiment.proposal_calls == 0


def test_legality_stats_by_mode(tmp_path):
    archive, _, engine = setup(tmp_path)
    assert engine.run("random", lambda: propose_random(candidate(), seed=1))
    assert engine.run("reflective", lambda: propose_reflective(candidate("other"), [], model=ScriptedModel([response("ok")])) )
    assert engine.run("reflective", lambda: propose_reflective(candidate("bad"), [], model=ScriptedModel([response("sealed-secret")])) ) is None
    stats = archive.proposal_stats()
    assert stats["random"]["valid"] == 1
    assert stats["reflective"]["proposed"] == 2 and stats["reflective"]["rejected"] == 1


def test_constitutional_attempts_stop_at_three(tmp_path):
    _, governor, engine = setup(tmp_path)
    for index in range(3):
        engine.run("reflective", lambda i=index: propose_reflective(candidate(str(i)), [], model=ScriptedModel([response("sealed-secret")])) )
    assert governor.constitutional_violations == 3
    assert governor.should_stop(0) and governor.stopped_reason == "constitutional_violations"


def test_archive_proposal_has_audit_fields(tmp_path):
    archive, _, engine = setup(tmp_path)
    engine.run("random", lambda: propose_random(candidate(), seed=9, generation=1))
    row = archive.rows("proposals")[0]
    assert row["parent_ids_json"] and row["patch_json"] and row["proposer"] == "random:9"
    assert row["rationale"] and row["created_at"] and row["experiment_id"] == "rsi-v0"


def test_invalid_edit_declaration_rejects_before_evaluation(tmp_path):
    archive, governor, engine = setup(tmp_path)
    model = ScriptedModel([{
        **response(),
        "edit_declarations": [{
            "edit_id": "E1",
            "component": "harness",
            "hypothesis": "changes prompt",
            "targets_mode": "prompt failures",
        }],
    }])
    assert engine.run("reflective", lambda: propose_reflective(candidate(), [], model=model)) is None
    assert governor.experiment.task_runs == 0
    assert archive.proposal_stats()["reflective"]["reasons"] == {"static_validation": 1}


@pytest.mark.parametrize("declarations", [
    None,
    "scalar",
    [{
        "edit_id": "E1",
        "component": "prompt",
        "hypothesis": 1,
        "targets_mode": "retry failures",
    }],
])
def test_malformed_edit_declaration_is_rejected_and_archived(tmp_path, declarations):
    archive, governor, engine = setup(tmp_path)
    model = ScriptedModel([{
        **response(),
        "edit_declarations": declarations,
    }])
    assert engine.run("reflective", lambda: propose_reflective(candidate(), [], model=model)) is None
    assert governor.experiment.task_runs == 0
    row = archive.rows("proposals")[0]
    payload = json.loads(row["patch_json"])[-1]["edit_declarations"]
    assert payload == declarations
    assert archive.proposal_stats()["reflective"]["reasons"] == {"static_validation": 1}


def test_valid_edit_declaration_is_archived_without_changing_candidate_id(tmp_path):
    archive, _, engine = setup(tmp_path)
    parent = candidate()
    model = ScriptedModel([{
        **response(),
        "edit_declarations": [{
            "edit_id": "E1",
            "component": "prompt",
            "hypothesis": "clarifies the recovery procedure",
            "targets_mode": "retry failures",
            "predicted_affected": ["dev-1"],
            "retroactive_check": "replay one failed trace",
        }],
    }])
    result = engine.run("reflective", lambda: propose_reflective(parent, [], model=model))
    assert result is not None
    assert result.edit_declarations[0].edit_id == "E1"
    assert archive.rows("candidates")[0]["patch_json"].find("edit_declarations") >= 0

    proposal_row = archive.rows("proposals")[0]
    assert json.loads(proposal_row["patch_json"])[-1]["edit_declarations"][0]["edit_id"] == "E1"
