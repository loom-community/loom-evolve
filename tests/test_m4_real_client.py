from __future__ import annotations

import json

import httpx
import pytest

from loom_evolve import Archive, ExperimentConfig
from loom_evolve.governor import GateRejected, Governor, Usage
from loom_evolve.real_client import Sub2APIClient, load_sub2api_key
from loom_evolve.suites.tasks import BuiltinTask


def test_request_user_agent_usage_and_pricing():
    seen = {}

    def handler(request):
        seen["headers"] = dict(request.headers)
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={
            "choices": [{"message": {"content": '{"operations": [], "rationale": "ok"}'}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
        })

    client = Sub2APIClient("secret-value", transport=httpx.MockTransport(handler),
                           user_agent="loom-test/1", input_price_per_million=10,
                           output_price_per_million=20)
    payload, tokens, cost = client.propose({"candidate_id": "x"})
    assert payload["rationale"] == "ok" and tokens == 120
    assert cost == pytest.approx(0.0014)
    assert seen["headers"]["user-agent"] == "loom-test/1"
    assert seen["headers"]["authorization"] == "Bearer secret-value"
    assert seen["body"]["model"] == "gpt-5.6-sol"


def test_retries_are_limited_to_three():
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(503, request=request)

    attempts = []
    client = Sub2APIClient("secret", transport=httpx.MockTransport(handler), max_retries=3,
                           before_attempt=lambda: attempts.append(True))
    with pytest.raises(RuntimeError, match="after 3 attempts"):
        client.complete("probe")
    assert calls == 3 and len(attempts) == 3


def test_env_parser_reads_only_named_variable(tmp_path, monkeypatch):
    monkeypatch.delenv("SUB2API_KEY", raising=False)
    path = tmp_path / "env"
    path.write_text("OTHER=do-not-use\nSUB2API_KEY=chosen\nLATER=ignored\n", encoding="utf-8")
    assert load_sub2api_key(env_path=path) == "chosen"


def test_governor_blocks_before_over_budget_call(tmp_path):
    config = ExperimentConfig(output_dir=tmp_path, budget_cost_cap=1, task_run_cap=1,
                              model_call_cap=1)
    governor = Governor(config)
    governor.record_run("a", Usage(task_runs=1, model_calls=1))
    called = False
    with pytest.raises(GateRejected, match="model_call_budget"):
        governor.reserve_run("b", Usage(task_runs=1, model_calls=1))
        called = True
    assert not called
    assert governor.experiment.task_runs == 1 and governor.experiment.model_calls == 1


def test_extraction_checker_accepts_flat_semantics_and_metadata():
    task = BuiltinTask("dev-extract-01", "dev", "extraction", 0)
    expected = task.expected(1701)
    assert task.check({**expected, "seed": 1701, "metadata": "ignored"}).success
    assert not task.check({**expected, "order.weight_kg": expected["order.weight_kg"] + 1,
                           "seed": 1701}).success


def test_archive_checkpoint_is_arm_specific(tmp_path):
    archive = Archive(tmp_path)
    archive.record_evaluation("same", arm="main", split="dev", task_id="t", seed=1,
                              success=True, score=1)
    assert archive.evaluation("same", arm="main", split="dev", task_id="t", seed=1)
    assert archive.evaluation("same", arm="ablation", split="dev", task_id="t", seed=1) is None


def test_governor_cumulative_initial_usage_blocks_before_call(tmp_path):
    config = ExperimentConfig(output_dir=tmp_path, budget_cost_cap=50, task_run_cap=300,
                              model_call_cap=300)
    governor = Governor(config)
    governor.experiment = Usage(task_runs=299, model_calls=299, cost=49.9)
    with pytest.raises(GateRejected):
        governor.reserve_run("next", Usage(task_runs=2, model_calls=1, cost=.01))
    assert governor.experiment.task_runs == 299


def test_key_never_enters_archive_or_logs(tmp_path, caplog):
    secret = "unique-super-secret-value"
    client = Sub2APIClient(secret, transport=httpx.MockTransport(lambda request: httpx.Response(200, json={
        "choices": [{"message": {"content": "ok"}}], "usage": {"total_tokens": 1},
    })))
    assert client.complete("hello").text == "ok"
    config = ExperimentConfig(output_dir=tmp_path, budget_cost_cap=1)
    archive = Archive(tmp_path); archive.start_experiment(config)
    on_disk = "".join(path.read_text(errors="ignore") for path in tmp_path.rglob("*") if path.is_file())
    assert secret not in on_disk and secret not in caplog.text
