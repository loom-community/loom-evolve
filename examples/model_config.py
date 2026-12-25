"""Shared model selection contract for executable examples."""
from __future__ import annotations

import os
from collections.abc import Iterable
from typing import Any
from urllib.parse import urlsplit

from loom import ScriptedModel


def _load_dotenv() -> None:
    """Load simple KEY=VALUE entries without exposing values in logs."""
    path = os.path.join(os.path.dirname(os.path.dirname(__file__)), ".env")
    try:
        with open(path, encoding="utf-8") as env_file:
            for raw_line in env_file:
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                name, value = line.split("=", 1)
                name = name.strip()
                if name and name not in os.environ:
                    os.environ[name] = value.strip().strip("'\"")
    except FileNotFoundError:
        pass


def _configured_value(*names: str) -> str | None:
    _load_dotenv()
    for name in names:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return None


def _configured_key() -> str | None:
    """Return the first non-blank configured key, without exposing it."""
    return _configured_value("LOOM_MODEL_API_KEY", "LOOM_API_KEY", "OPENAI_API_KEY")


def real_model_enabled() -> bool:
    """Apply the shared automatic/forced real-model selection contract."""
    value = os.environ.get("LOOM_REAL_MODEL", "").strip()
    if value not in {"", "0", "1"}:
        raise RuntimeError("LOOM_REAL_MODEL must be 0 or 1")
    if value == "1" and _configured_key() is None:
        raise RuntimeError("LOOM_REAL_MODEL=1 requires LOOM_MODEL_API_KEY or OPENAI_API_KEY")
    return value == "1" or (value == "" and _configured_key() is not None)


def make_model(scripted_events: Iterable[Any], *, model_name: str | None = None,
               base_url: str | None = None) -> Any:
    """Build the configured provider model or a deterministic scripted model."""
    if real_model_enabled():
        from loom.models import OpenAICompatibleModel
        return OpenAICompatibleModel(
            base_url=base_url or _configured_value("LOOM_MODEL_BASE_URL", "LOOM_BASE_URL") or "https://api.openai.com/v1",
            api_key=_configured_key(),
            model=model_name or _configured_value("LOOM_MODEL") or "gpt-4o-mini",
        )
    return ScriptedModel(list(scripted_events))


def print_model_mode(model: Any) -> None:
    """Print a safe startup line containing no credentials."""
    if isinstance(model, ScriptedModel):
        print("[model] scripted (zero-key deterministic)")
        return
    url = getattr(model, "base_url", "")
    host = urlsplit(url).hostname or "unknown"
    print(f"[model] real: {getattr(model, 'model', 'unknown')} @ {host}")


def print_no_model_mode(label: str = "MCP/Skills demo, no LLM") -> None:
    print(f"[model] none ({label})")


def configured_real_model(*, model_name: str | None = None, base_url: str | None = None) -> Any:
    """Construct a provider model solely to prove configuration injection."""
    return make_model([], model_name=model_name, base_url=base_url)
