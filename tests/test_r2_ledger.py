from __future__ import annotations

import multiprocessing
import time
from pathlib import Path

import pytest

from loom_evolve.ledger import Ledger, LedgerError


class FakeReply:
    def __init__(self, text="ok", prompt_tokens=10, completion_tokens=5):
        self.text = text
        self.prompt_tokens = prompt_tokens
        self.completion_tokens = completion_tokens
        self.total_tokens = prompt_tokens + completion_tokens


class FakeClient:
    def __init__(self, delay=0):
        self.calls = 0
        self.delay = delay

    def complete(self, prompt, *, max_tokens=1000, **kwargs):
        self.calls += 1
        if self.delay:
            time.sleep(self.delay)
        return FakeReply(text=prompt)

    def cost(self, reply):
        return reply.prompt_tokens * 20 / 1_000_000 + reply.completion_tokens * 120 / 1_000_000


def test_call_is_deduplicated_and_totals(tmp_path):
    ledger = Ledger(tmp_path)
    client = FakeClient()
    first = ledger.call("r1/0/dev-extract-01", "hello", 100, client)
    second = ledger.call("r1/0/dev-extract-01", "hello", 100, client)
    assert first == second
    assert client.calls == 1
    assert first["input_tokens"] == 10 and first["output_tokens"] == 5
    assert ledger.totals()["calls"] == 1


def test_group_and_global_budget_are_enforced(tmp_path):
    ledger = Ledger(tmp_path)
    ledger._limits["group_calls"] = 1
    client = FakeClient()
    ledger.call("r1/0/a", "x", 100, client)
    with pytest.raises(LedgerError):
        ledger.call("r1/0/b", "x", 100, client)


def test_tampering_is_detected(tmp_path):
    ledger = Ledger(tmp_path)
    ledger.call("r1/0/a", "x", 100, FakeClient())
    path = tmp_path / "ledger.jsonl"
    path.write_text(path.read_text().replace('"text":"x"', '"text":"evil"'), encoding="utf-8")
    with pytest.raises(LedgerError, match="tamper"):
        Ledger(tmp_path).totals()


def _worker(root: str, ready):
    ledger = Ledger(Path(root))
    ready.set()
    ledger.call("r1/0/shared", "x", 100, FakeClient(delay=0.1))


def test_cross_process_calls_are_serialized_and_deduplicated(tmp_path):
    ctx = multiprocessing.get_context("fork")
    events = [ctx.Event(), ctx.Event()]
    processes = [ctx.Process(target=_worker, args=(str(tmp_path), event)) for event in events]
    for process in processes:
        process.start()
    for event in events:
        assert event.wait(5)
    for process in processes:
        process.join(5)
        assert process.exitcode == 0
    assert Ledger(tmp_path).totals()["calls"] == 1


def test_budget_caps_are_optional_record_only(tmp_path):
    # No caps passed: unlimited, accounting still recorded.
    ledger = Ledger(tmp_path)
    client = FakeClient()
    for i in range(5):
        ledger.call(f"r1/{i}/a", "x", 100, client)
    assert ledger.totals()["calls"] == 5
    assert ledger.totals()["cost"] > 0


def test_explicit_caps_are_enforced(tmp_path):
    ledger = Ledger(tmp_path, calls=1, cost=100.0, group_calls=10)
    client = FakeClient()
    ledger.call("r1/0/a", "x", 100, client)
    with pytest.raises(LedgerError, match="budget exhausted"):
        ledger.call("r1/1/b", "x", 100, client)
    cost_capped = Ledger(tmp_path / "c", cost=0.0)
    with pytest.raises(LedgerError, match="budget exhausted"):
        cost_capped.call("r1/0/a", "x", 100, client)
