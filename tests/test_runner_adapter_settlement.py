from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from loom.workflow import NodeBase, WorkflowSpec

from loom_evolve import runner_adapter
from loom_evolve.config import ExperimentConfig
from loom_evolve.governor import GateRejected, Governor, Usage


def workflow_spec() -> WorkflowSpec:
    return WorkflowSpec(
        name="settlement",
        nodes=[NodeBase(id="answer", type="rule", config={"result": {"value": "ok"}})],
        entry="answer",
    )


def make_governor(tmp_path, **kwargs) -> Governor:
    return Governor(ExperimentConfig(output_dir=tmp_path, **kwargs))


def fake_runner(monkeypatch, *, result=None, error=None):
    calls = []

    class FakeRunner:
        def __init__(self, spec, registry=None):
            del spec, registry

        async def run(self, inputs, *, run_id):
            calls.append((inputs, run_id))
            if error is not None:
                raise error
            return result

    monkeypatch.setattr(runner_adapter, "Runner", FakeRunner)
    return calls


def read_events(tmp_path):
    path = next((tmp_path / "journals" / "candidate").glob("*.jsonl"))
    return path, [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


@pytest.mark.asyncio
async def test_success_settles_once_and_repeated_evaluation_does_not_rerun(tmp_path, monkeypatch):
    calls = fake_runner(
        monkeypatch,
        result=SimpleNamespace(status="completed", events=[{"kind": "node_completed"}],
                               outputs={"answer": "ok"}, state={}),
    )
    governor = make_governor(tmp_path, task_run_cap=1)
    adapter = runner_adapter.RunnerAdapter(tmp_path, governor)

    first = await adapter.evaluate("candidate", workflow_spec(), {"input": 1},
                                   task_id="task", seed=7,
                                   checker=lambda output: (True, 0.75))
    assert first.success and first.score == 0.75
    assert governor.experiment.task_runs == 1
    assert governor.candidates["candidate"].task_runs == 1
    assert len(calls) == 1

    with pytest.raises(GateRejected, match="run_already_settled"):
        await adapter.evaluate("candidate", workflow_spec(), {"input": 1},
                               task_id="task", seed=7)
    assert len(calls) == 1
    _, events = read_events(tmp_path)
    assert [event["kind"] for event in events][-1] == "run_settled"
    assert events[-1]["status"] == "completed"


@pytest.mark.asyncio
async def test_existing_terminal_journal_blocks_new_adapter_retry(tmp_path, monkeypatch):
    fake_runner(
        monkeypatch,
        result=SimpleNamespace(status="completed", events=[], outputs={}, state={}),
    )
    first_governor = make_governor(tmp_path)
    first = runner_adapter.RunnerAdapter(tmp_path, first_governor)
    await first.evaluate("candidate", workflow_spec(), {}, task_id="task", seed=7)

    second_governor = make_governor(tmp_path)
    second = runner_adapter.RunnerAdapter(tmp_path, second_governor)
    with pytest.raises(GateRejected, match="run_already_settled"):
        await second.evaluate("candidate", workflow_spec(), {}, task_id="task", seed=7)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "status"),
    [(RuntimeError("runner failed"), "failed"), (asyncio.CancelledError(), "cancelled")],
)
async def test_runner_failures_settle_projected_usage_and_write_terminal_event(
    tmp_path, monkeypatch, error, status
):
    fake_runner(monkeypatch, error=error)
    governor = make_governor(tmp_path, task_run_cap=1)
    adapter = runner_adapter.RunnerAdapter(tmp_path, governor)

    with pytest.raises(asyncio.CancelledError if status == "cancelled" else RuntimeError):
        await adapter.evaluate("candidate", workflow_spec(), {}, task_id="task", seed=7)

    assert governor.experiment.task_runs == 1
    _, events = read_events(tmp_path)
    assert events[-1]["kind"] == "run_settled"
    assert events[-1]["status"] == status


@pytest.mark.asyncio
async def test_checker_failure_settles_usage_and_is_recorded(tmp_path, monkeypatch):
    fake_runner(
        monkeypatch,
        result=SimpleNamespace(status="completed", events=[{"kind": "node_completed"}],
                               outputs={"answer": "ok"}, state={}),
    )
    governor = make_governor(tmp_path, task_run_cap=1)
    adapter = runner_adapter.RunnerAdapter(tmp_path, governor)

    def checker(_output):
        raise ValueError("checker failed")

    with pytest.raises(ValueError, match="checker failed"):
        await adapter.evaluate("candidate", workflow_spec(), {}, task_id="task", seed=7,
                               checker=checker)

    assert governor.experiment.task_runs == 1
    _, events = read_events(tmp_path)
    assert events[-1]["status"] == "checker_failed"


@pytest.mark.asyncio
async def test_journal_write_failure_keeps_reservation_fail_closed(tmp_path, monkeypatch):
    fake_runner(
        monkeypatch,
        result=SimpleNamespace(status="completed", events=[], outputs={"answer": "ok"}, state={}),
    )
    governor = make_governor(tmp_path, task_run_cap=1)
    adapter = runner_adapter.RunnerAdapter(tmp_path, governor)

    def fail_write(self, payload, *, encoding=None):
        del self, payload, encoding
        raise OSError("disk full")

    monkeypatch.setattr(type(tmp_path), "write_text", fail_write, raising=False)
    with pytest.raises(OSError, match="disk full"):
        await adapter.evaluate("candidate", workflow_spec(), {}, task_id="task", seed=7)

    assert governor.experiment.task_runs == 0
    assert len(governor.reservations) == 1
    with pytest.raises(GateRejected, match="run_already_reserved"):
        await adapter.evaluate("candidate", workflow_spec(), {}, task_id="task", seed=7)


@pytest.mark.asyncio
async def test_journal_digest_failure_keeps_reservation_fail_closed(tmp_path, monkeypatch):
    fake_runner(
        monkeypatch,
        result=SimpleNamespace(status="completed", events=[], outputs={"answer": "ok"}, state={}),
    )
    governor = make_governor(tmp_path, task_run_cap=1)
    adapter = runner_adapter.RunnerAdapter(tmp_path, governor)

    def fail_digest(_payload):
        raise RuntimeError("digest unavailable")

    monkeypatch.setattr(runner_adapter.hashlib, "sha256", fail_digest)
    with pytest.raises(RuntimeError, match="digest unavailable"):
        await adapter.evaluate("candidate", workflow_spec(), {}, task_id="task", seed=7)

    assert governor.experiment.task_runs == 0
    assert len(governor.reservations) == 1


@pytest.mark.asyncio
async def test_budget_unavailable_rejects_before_runner(tmp_path, monkeypatch):
    calls = fake_runner(
        monkeypatch,
        result=SimpleNamespace(status="completed", events=[], outputs={}, state={}),
    )
    governor = make_governor(tmp_path, task_run_cap=1)
    governor.record_run("other", governor.experiment.__class__(task_runs=1))
    adapter = runner_adapter.RunnerAdapter(tmp_path, governor)

    with pytest.raises(GateRejected, match="experiment_task_run_budget"):
        await adapter.evaluate("candidate", workflow_spec(), {}, task_id="task", seed=7)
    assert calls == []


def test_governor_reservation_and_settlement_are_idempotent(tmp_path):
    governor = make_governor(tmp_path, task_run_cap=1)
    usage = Usage(task_runs=1, steps=1)
    governor.reserve_run("candidate", Usage(task_runs=1), reservation_id="run-1")
    with pytest.raises(GateRejected, match="experiment_task_run_budget"):
        governor.reserve_run("other", Usage(task_runs=1), reservation_id="run-2")

    assert governor.settle_run("run-1", usage, status="completed") == usage
    assert governor.settle_run("run-1", Usage(task_runs=9), status="completed") == usage
    with pytest.raises(GateRejected, match="run_already_settled"):
        governor.settle_run("run-1", usage, status="failed")


def test_over_budget_settlement_commits_once_and_fails_closed(tmp_path):
    governor = make_governor(tmp_path, task_run_cap=1)
    governor.reserve_run("candidate", Usage(task_runs=1), reservation_id="run-1")

    with pytest.raises(GateRejected, match="run_budget"):
        governor.settle_run("run-1", Usage(task_runs=1, steps=21), status="completed")

    assert governor.experiment.task_runs == 1
    assert governor.experiment.steps == 21
    assert not governor.reservations
    assert governor.settle_run("run-1", Usage(task_runs=1), status="completed").steps == 21


@pytest.mark.parametrize(
    ("cap_kwargs", "usage", "reason"),
    [
        ({"budget_cost_cap": 1.0}, Usage(cost=1.01), "experiment_cost_budget"),
        ({"task_run_cap": 1}, Usage(task_runs=2), "experiment_task_run_budget"),
        ({"model_call_cap": 1}, Usage(model_calls=2), "experiment_model_call_budget"),
        ({"candidate_task_run_cap": 1}, Usage(task_runs=2), "candidate_task_run_budget"),
    ],
)
def test_settlement_global_cap_failure_is_before_commit_and_fail_closed(
    tmp_path, cap_kwargs, usage, reason
):
    governor = make_governor(tmp_path, **cap_kwargs)
    governor.reserve_run("candidate", Usage(), reservation_id="run-1")

    with pytest.raises(GateRejected, match=reason):
        governor.settle_run("run-1", usage)

    assert governor.experiment == Usage()
    assert governor.candidates == {}
    assert governor.reservations["run-1"] == ("candidate", Usage())
    assert "run-1" not in governor.settlements


@pytest.mark.parametrize(
    ("cap_kwargs", "usage"),
    [
        ({"budget_cost_cap": 1.0}, Usage(cost=1.0)),
        ({"task_run_cap": 1}, Usage(task_runs=1)),
        ({"model_call_cap": 1}, Usage(model_calls=1)),
        ({"candidate_task_run_cap": 1}, Usage(task_runs=1)),
    ],
)
def test_settlement_global_cap_boundary_is_committed_once(tmp_path, cap_kwargs, usage):
    governor = make_governor(tmp_path, **cap_kwargs)
    governor.reserve_run("candidate", usage, reservation_id="run-1")

    assert governor.settle_run("run-1", usage) == usage
    assert governor.experiment == usage
    assert governor.candidates["candidate"] == usage
    assert not governor.reservations

    assert governor.settle_run("run-1", Usage(task_runs=99, model_calls=99, cost=99),
                               status="completed") == usage
    assert governor.experiment == usage
    assert governor.candidates["candidate"] == usage
