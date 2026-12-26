from __future__ import annotations

import json

import pytest
from loom.models import OpenAICompatibleModel

from examples.rsi_spec_evolution import RSIModelAdapter, build_rsi_model


def test_rsi_adapter_calls_injected_model_and_parses_json():
    calls: list[tuple[str, dict, str]] = []

    def transport(url, payload, key):
        calls.append((url, payload, key))
        return {
            "choices": [{"message": {"content": json.dumps({
                "operations": [], "rationale": "from transport"
            })}}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 7},
        }

    model = OpenAICompatibleModel(
        base_url="https://example.test/v1", api_key="test-key", model="test-model",
        transport=transport,
    )
    response, tokens, cost = RSIModelAdapter(model).propose({"candidate_id": "c1"})

    assert calls and calls[0][0].endswith("/chat/completions")
    assert calls[0][2] == "test-key"
    assert response["rationale"] == "from transport"
    assert tokens == 18
    assert cost == 0.0


def test_rsi_adapter_reports_invalid_json():
    model = OpenAICompatibleModel(
        base_url="https://example.test/v1", api_key="test-key", model="test-model",
        transport=lambda *_: {
            "choices": [{"message": {"content": "not json"}}], "usage": {}
        },
    )

    with pytest.raises(ValueError, match="invalid JSON"):
        RSIModelAdapter(model).propose({"candidate_id": "c1"})


def test_rsi_model_selection_is_scripted_without_keys(monkeypatch):
    monkeypatch.setenv("LOOM_REAL_MODEL", "0")
    monkeypatch.delenv("LOOM_MODEL_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    model = build_rsi_model([])

    assert type(model).__name__ == "ScriptedModel"


def test_rsi_adapter_collects_async_model_events():
    class FakeModel:
        async def complete(self, request):
            yield type("Event", (), {"kind": "text", "text": '{"operations": [], "rationale": "ok"}',
                                      "input_tokens": 2, "output_tokens": 3, "cost": 0.0})()

    response, tokens, _ = RSIModelAdapter(FakeModel()).propose({})
    assert response == {"operations": [], "rationale": "ok"}
    assert tokens == 5
