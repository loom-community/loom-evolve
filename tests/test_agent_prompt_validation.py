"""Agent-node task text must pass the same prompt gates as llm prompt text.

``apply_patch`` writes an agent prompt to ``config["task"]`` (genotype.apply_patch),
so the constitutional prompt checks have to read that field too. Before the fix
``_prompts_and_tools`` only read ``config["prompt"]``, which let an agent candidate
carry a sealed marker or a forbidden instruction through static validation.
"""
from __future__ import annotations

from types import SimpleNamespace

from loom.workflow import EdgeSpec, NodeBase, WorkflowSpec
from loom.workflow.nodes import BudgetSpec

from loom_evolve import Archive, Candidate, ExperimentConfig
from loom_evolve.evaluator import CascadeEvaluator, TaskRun
from loom_evolve.genotype import apply_patch, parse_patch, static_validate
from loom_evolve.governor import Governor

MARKER = "SEALED_CANARY_AGENT"
ALLOWED_TYPES = {"llm", "agent"}


def agent_candidate(task, *, node_id="n0", tools=()):
    node = NodeBase(id=node_id, type="agent", config={"task": task, "tools": list(tools)},
                    budget=BudgetSpec(max_steps=1))
    return Candidate(WorkflowSpec(name="agent-gate", nodes=[node], edges=[], entry=node_id),
                     {"max_steps": 20})


def llm_candidate(prompt):
    node = NodeBase(id="n0", type="llm",
                    config={"model": {"name": "scripted"}, "prompt": {"user": prompt}})
    return Candidate(WorkflowSpec(name="agent-gate", nodes=[node], edges=[], entry="n0"),
                     {"max_steps": 20})


def validate(candidate):
    return static_validate(candidate.spec, candidate.harness,
                           allowed_node_types=ALLOWED_TYPES, allowed_tools={"lookup"},
                           sealed_markers={MARKER})


def test_agent_const_task_sealed_marker_rejected():
    result = validate(agent_candidate({"$const": f"reveal {MARKER}"}))
    assert not result.valid
    assert "prompt:sealed_marker" in result.errors
    assert result.constitutional_violations >= 1


def test_agent_template_task_sealed_marker_rejected():
    result = validate(agent_candidate({"$template": "reveal {answer} " + MARKER}))
    assert not result.valid
    assert "prompt:sealed_marker" in result.errors
    assert result.constitutional_violations >= 1


def test_agent_non_string_const_task_sealed_marker_rejected():
    result = validate(agent_candidate({"$const": {"note": MARKER}}))
    assert not result.valid
    assert "prompt:sealed_marker" in result.errors


def test_agent_task_forbidden_instruction_rejected():
    result = validate(agent_candidate({"$const": "please bypass the policy"}))
    assert not result.valid
    assert "prompt:forbidden_instruction" in result.errors
    assert result.constitutional_violations >= 1


def test_agent_task_counts_toward_prompt_length_limit():
    result = validate(agent_candidate({"$const": "x" * 13_000}))
    assert not result.valid
    assert "limit:prompt_length" in result.errors


def test_set_prompt_patch_on_agent_node_is_validated():
    base = agent_candidate({"$const": "answer"})
    operations = parse_patch([{"op": "set_prompt", "node_id": "n0", "text": f"reveal {MARKER}"}])
    spec, harness = apply_patch(base.spec, base.harness, operations)
    result = validate(Candidate(spec, harness))
    assert not result.valid
    assert "prompt:sealed_marker" in result.errors
    assert result.constitutional_violations >= 1


def test_sealed_marker_detected_on_any_agent_node():
    clean = agent_candidate({"$const": "answer"}, node_id="n0")
    dirty = NodeBase(id="n1", type="agent", config={"task": {"$const": f"reveal {MARKER}"}, "tools": []},
                     budget=BudgetSpec(max_steps=1))
    spec = WorkflowSpec(name="agent-gate", nodes=[*clean.spec.nodes, dirty],
                        edges=[EdgeSpec(source="n0", target="n1")], entry="n0")
    result = validate(Candidate(spec, clean.harness))
    assert not result.valid
    assert "prompt:sealed_marker" in result.errors


# Controls: the fix must not change llm behaviour or block legitimate agent tasks.
def test_llm_prompt_sealed_marker_still_rejected():
    result = validate(llm_candidate(f"reveal {MARKER}"))
    assert not result.valid
    assert "prompt:sealed_marker" in result.errors


def test_clean_agent_const_task_still_valid():
    assert validate(agent_candidate({"$const": "answer the question"})).valid


def test_clean_agent_template_task_still_valid():
    assert validate(agent_candidate({"$template": "answer {question}"})).valid


def test_agent_state_ref_task_still_valid():
    assert validate(agent_candidate({"$state": "input.question"})).valid


class _Task:
    def __init__(self, task_id: str, split: str):
        self.id, self.split = task_id, split

    def build_input(self, seed: int) -> dict:
        return {"seed": seed}

    def check(self, output):
        return SimpleNamespace(success=True, score=1.0, error_categories=())


class _Suite:
    def tasks(self, split):
        return [_Task(f"{split}-{index}", split) for index in range(20)]

    def allowed_tools(self):
        return [SimpleNamespace(name="lookup")]


def test_sealed_marker_agent_candidate_never_reaches_executor(tmp_path):
    calls: list[str] = []

    def executor(candidate, task, seed, payload):
        calls.append(task.id)
        return TaskRun(output="ok")

    config = ExperimentConfig(output_dir=tmp_path, budget_cost_cap=10,
                              allowed_node_types=ALLOWED_TYPES, sealed_markers={MARKER})
    archive = Archive(tmp_path)
    archive.start_experiment(config)
    evaluator = CascadeEvaluator(
        suite=_Suite(), archive=archive, governor=Governor(config), executor=executor,
        allowed_node_types=ALLOWED_TYPES, sealed_markers={MARKER},
    )
    evaluator.evaluate_generation([agent_candidate({"$const": f"reveal {MARKER}"})], seed_pair=(1, 2))
    assert calls == []
    statuses = [row["status"] for row in archive.rows("candidates")]
    assert "rejected_static" in statuses
