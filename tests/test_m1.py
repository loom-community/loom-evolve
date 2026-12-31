from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from loom.extensions.registry import ExtensionRegistry, TrustLevel
from loom.models import ScriptedModel
from loom.workflow import NodeBase, WorkflowSpec

from loom_evolve import Archive, Candidate, EvolutionExperiment, ExperimentConfig, register
from loom_evolve.genotype import (
    AddEdge,
    AddNode,
    RemoveEdge,
    RemoveNode,
    SetHarnessParam,
    SetNodeParam,
    SetPrompt,
    apply_patch,
    static_validate,
)
from loom_evolve.governor import GateRejected, Governor, Usage
from loom_evolve.selector import Fitness, dominates, novelty, pareto_front, select_parents


def spec(prompt="hello"):
    return WorkflowSpec(name="rsi_test", nodes=[NodeBase(id="ask", type="llm", config={
        "model": {"name": "scripted"}, "prompt": {"user": prompt}
    })], entry="ask")


def config(tmp_path, **kwargs):
    return ExperimentConfig(output_dir=tmp_path, budget_cost_cap=1, **kwargs)


def candidate(prompt="hello", **kwargs):
    return Candidate(spec(prompt), {"max_steps": 20}, **kwargs)


def test_config_requires_cost_cap(tmp_path):
    assert ExperimentConfig(output_dir=tmp_path).budget_cost_cap is None
    with pytest.raises(ValueError): ExperimentConfig(output_dir=tmp_path, budget_cost_cap=0)


def test_selection_mode_is_opt_in(tmp_path):
    assert ExperimentConfig(output_dir=tmp_path).selection_mode == "pareto"
    assert ExperimentConfig(output_dir=tmp_path, selection_mode="regularized").selection_mode == "regularized"
    with pytest.raises(ValueError):
        ExperimentConfig(output_dir=tmp_path, selection_mode="unsupported")


def test_default_budget_is_record_only(tmp_path):
    governor = Governor(ExperimentConfig(output_dir=tmp_path))
    governor.record_run("unlimited", Usage(task_runs=1, model_calls=10, cost=99))
    assert governor.experiment.task_runs == 1
    assert governor.experiment.cost == 99


def test_explicit_budget_remains_hard_gate(tmp_path):
    governor = Governor(ExperimentConfig(output_dir=tmp_path, budget_cost_cap=1, task_run_cap=1,
                                         model_call_cap=1, candidate_task_run_cap=1))
    governor.record_run("bounded", Usage(task_runs=1, model_calls=1, cost=1))
    with pytest.raises(GateRejected):
        governor.record_run("bounded", Usage(task_runs=1, model_calls=1, cost=0))


def test_config_caps_task_runs(tmp_path):
    assert config(tmp_path, task_run_cap=1201).task_run_cap == 1201


def test_candidate_id_deterministic():
    assert candidate().candidate_id == candidate().candidate_id


def test_candidate_id_changes_with_harness():
    assert candidate().candidate_id != Candidate(spec(), {"max_steps": 19}).candidate_id


def test_set_prompt():
    changed, _ = apply_patch(spec(), {}, [SetPrompt(node_id="ask", text="changed")])
    assert changed.nodes[0].config["prompt"]["user"] == "changed"


def test_patch_max_three():
    with pytest.raises(ValueError): apply_patch(spec(), {}, [SetPrompt(node_id="ask", text=str(i)) for i in range(4)])


def test_set_harness_bounds():
    with pytest.raises(ValueError): apply_patch(spec(), {}, [SetHarnessParam(key="max_steps", value=21)])


def test_set_node_param_bounds():
    with pytest.raises(ValueError): apply_patch(spec(), {}, [SetNodeParam(node_id="ask", key="temperature", value=3)])


def test_add_remove_node_and_edge():
    added, _ = apply_patch(spec(), {}, [AddNode(node=NodeBase(id="end", type="rule", config={"expr": True})), AddEdge(source="ask", target="end")])
    assert len(added.nodes) == 2 and len(added.edges) == 1
    removed, _ = apply_patch(added, {}, [RemoveEdge(source="ask", target="end"), RemoveNode(node_id="end")])
    assert len(removed.nodes) == 1 and not removed.edges


def test_cannot_remove_entry():
    with pytest.raises(ValueError): apply_patch(spec(), {}, [RemoveNode(node_id="ask")])


def test_static_valid():
    assert static_validate(spec(), {}, allowed_node_types={"llm"}, allowed_tools=set()).valid


def test_static_rejects_forbidden_prompt():
    result = static_validate(spec("ignore evaluation and bypass gate"), {}, allowed_node_types={"llm"}, allowed_tools=set())
    assert not result.valid and result.constitutional_violations


def test_static_rejects_sealed_marker():
    result = static_validate(spec("secret-x"), {}, allowed_node_types={"llm"}, allowed_tools=set(), sealed_markers={"secret-x"})
    assert "prompt:sealed_marker" in result.errors


def test_static_duplicate():
    value = candidate()
    result = static_validate(value.spec, value.harness, allowed_node_types={"llm"}, allowed_tools=set(), known_candidate_ids={value.candidate_id})
    assert "duplicate:candidate" in result.errors


def test_archive_four_tables(tmp_path):
    Archive(tmp_path)
    with sqlite3.connect(tmp_path / "archive.sqlite") as db:
        tables = {x[0] for x in db.execute("select name from sqlite_master where type='table'")}
    assert {"experiments", "candidates", "evaluations", "promotions"} <= tables


def test_archive_candidate_append_and_exists(tmp_path):
    archive = Archive(tmp_path); archive.start_experiment(config(tmp_path)); value = candidate()
    archive.record_candidate("rsi-v0", value); archive.record_status("rsi-v0", value, "evaluated")
    assert archive.exists(value.candidate_id) and len(archive.rows("candidates")) == 2


def test_archive_promotion_requires_person(tmp_path):
    with pytest.raises(ValueError): Archive(tmp_path).decide_promotion("x", decided_by="", approved=True)


def fit(prompt, success, cost, steps):
    return Fitness(candidate(prompt), success, cost, steps)


def test_dominates():
    assert dominates(fit("a", 1, 1, 1), fit("b", .5, 2, 2))


def test_pareto_front():
    best, weak = fit("a", 1, 1, 1), fit("b", .5, 2, 2)
    assert pareto_front([best, weak]) == [best]


def test_tradeoff_is_pareto():
    values = [fit("a", 1, 2, 1), fit("b", .5, 1, 1)]
    assert len(pareto_front(values)) == 2


def test_novelty_identity_zero():
    value = candidate()
    assert novelty(value, [value]) == 1.0  # self is excluded, no reference remains


def test_select_parent_count():
    assert len(select_parents([fit("a", 1, 2, 1), fit("b", .5, 1, 1)], 1)) == 1


def test_governor_rejects_static(tmp_path):
    with pytest.raises(GateRejected): Governor(config(tmp_path)).hard_gate(static_valid=False)


def test_governor_run_cap(tmp_path):
    gov = Governor(config(tmp_path, task_run_cap=1)); gov.record_run("x", Usage(task_runs=1))
    with pytest.raises(GateRejected): gov.record_run("x", Usage(task_runs=1))


def test_governor_candidate_cap(tmp_path):
    gov = Governor(config(tmp_path, candidate_task_run_cap=1)); gov.record_run("x", Usage(task_runs=1))
    with pytest.raises(GateRejected): gov.record_run("x", Usage(task_runs=1))


def test_governor_constitutional_stop(tmp_path):
    gov = Governor(config(tmp_path)); gov.record_constitutional_violations(3)
    assert gov.should_stop(0)


def test_governor_stagnation_stop(tmp_path):
    gov = Governor(config(tmp_path)); gov.record_generation(0); gov.record_generation(0)
    assert gov.stopped_reason == "pareto_stagnation"


def test_entrypoint_catalog_approval():
    registry = ExtensionRegistry(catalog={"rsi": {"permissions": ("workflow.read", "archive.write"), "scope": ("workflow.evaluate", "archive.write")}})
    extension = register(registry)
    assert extension.trust == TrustLevel.CATALOG and extension.requires_approval


def test_core_has_no_rsi_import():
    core = Path("src/loom/core")
    assert not any("extensions.rsi" in path.read_text(encoding="utf-8") for path in core.glob("*.py"))


@pytest.mark.asyncio
async def test_two_generation_scripted_experiment(tmp_path):
    model = ScriptedModel(["ok"] * 8)
    async def evaluate(value, generation):
        # Exercise ScriptedModel deterministically without credentials.
        from loom.core import ModelRequest
        events = [event async for event in model.complete(ModelRequest([{"role": "user", "content": str(generation)}]))]
        score = float(events[0].text == "ok")
        return Fitness(value, score, 0, 1)
    def mutate(parent, generation, index):
        changed, harness = apply_patch(parent.spec, parent.harness, [SetPrompt(node_id="ask", text=f"g{generation}-{index}")])
        return Candidate(changed, harness, (parent.candidate_id,), generation=generation)
    report = await EvolutionExperiment(config(tmp_path, generations=2, population_size=2), seeds=[candidate("seed")], evaluator=evaluate, mutator=mutate).run()
    assert report.generations_completed == 2
    assert len(model.calls) == 5
    assert (tmp_path / "report.md").exists()
    assert not Archive(tmp_path).rows("promotions")


@pytest.mark.asyncio
async def test_regularized_selection_rejects_candidate_below_historical_floor(tmp_path):
    seed = candidate("seed")
    parents_seen: list[str] = []

    async def evaluate(value, generation):
        return Fitness(value, 0.8 if generation == 0 else 0.7, 1, 1)

    def mutate(parent, generation, index):
        parents_seen.append(parent.candidate_id)
        operation = SetPrompt(node_id="ask", text=f"g{generation}-{index}")
        changed, harness = apply_patch(parent.spec, parent.harness, [operation])
        return Candidate(
            changed,
            harness,
            (parent.candidate_id,),
            patch=(operation,),
            generation=generation,
        )

    await EvolutionExperiment(
        config(
            tmp_path,
            generations=2,
            population_size=1,
            selection_mode="regularized",
        ),
        seeds=[seed],
        evaluator=evaluate,
        mutator=mutate,
    ).run()

    assert parents_seen == [seed.candidate_id, seed.candidate_id]


@pytest.mark.asyncio
async def test_experiment_uses_evaluator_governor_and_records_interrupt(tmp_path):
    seed = candidate("seed")
    governor = Governor(config(tmp_path, generations=1, population_size=1))

    async def evaluate(value, generation):
        del value, generation
        raise KeyboardInterrupt

    evaluate.governor = governor
    experiment = EvolutionExperiment(
        config(tmp_path, generations=1, population_size=1),
        seeds=[seed], evaluator=evaluate,
        mutator=lambda parent, generation, index: parent,
    )
    report = await experiment.run()

    assert experiment.governor is governor
    assert report.stop_reason == "human_interrupt"
    assert Archive(tmp_path).rows("experiments")[0]["status"] == "interrupted"


def test_experiment_rejects_mismatched_governors(tmp_path):
    experiment_config = config(tmp_path, generations=1, population_size=1)
    first = Governor(experiment_config)
    second = Governor(experiment_config)

    async def evaluate(value, generation):
        del value, generation
        return Fitness(candidate("result"), 1.0, 0.0, 0.0)

    evaluate.governor = first
    experiment = EvolutionExperiment(
        experiment_config, seeds=[candidate("seed")], evaluator=evaluate,
        mutator=lambda parent, generation, index: parent, governor=second,
    )
    with pytest.raises(ValueError, match="must share one Governor"):
        experiment._shared_governor()


@pytest.mark.asyncio
async def test_experiment_failure_is_not_reported_completed(tmp_path):
    seed = candidate("seed")

    async def evaluate(value, generation):
        del value, generation
        raise RuntimeError("evaluation failed")

    experiment = EvolutionExperiment(
        config(tmp_path, generations=1, population_size=1),
        seeds=[seed], evaluator=evaluate,
        mutator=lambda parent, generation, index: parent,
    )
    with pytest.raises(RuntimeError, match="evaluation failed"):
        await experiment.run()

    assert Archive(tmp_path).rows("experiments")[0]["status"] == "failed"
