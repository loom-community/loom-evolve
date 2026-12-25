"""OpenAI-compatible real-model adapter; credentials are supplied by the host."""
from __future__ import annotations

import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx


@dataclass(frozen=True)
class ModelReply:
    text: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


class Sub2APIClient:
    """Minimal injected-key client for the sub2api OpenAI-compatible endpoint.

    The key is never represented in logs or serialized replies. The runner owns
    credential loading; this class only receives the value for the request.
    """

    def __init__(self, api_key: str, *, base_url: str = "https://sub2api.chengying-she.top/v1",
                 model: str = "gpt-5.6-sol", user_agent: str = "loom-rsi-m4/0.4",
                 transport: httpx.BaseTransport | None = None, timeout: float = 120.0,
                 max_retries: int = 3, input_price_per_million: float = 0.0,
                 output_price_per_million: float = 0.0,
                 before_attempt: Callable[[], None] | None = None):
        if not api_key:
            raise ValueError("api key is required")
        self._api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.user_agent = user_agent
        self.timeout = timeout
        self.max_retries = max_retries
        self.input_price_per_million = input_price_per_million
        self.output_price_per_million = output_price_per_million
        self.before_attempt = before_attempt
        self._transport = transport

    def _request(self, messages: list[dict[str, str]], *, temperature: float = 0.0,
                 max_tokens: int = 1200) -> ModelReply:
        headers = {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json",
                   "User-Agent": self.user_agent}
        payload = {"model": self.model, "messages": messages, "temperature": temperature,
                   "max_tokens": max_tokens}
        last: Exception | None = None
        for attempt in range(self.max_retries):
            try:
                if self.before_attempt is not None:
                    self.before_attempt()
                with httpx.Client(timeout=self.timeout, transport=self._transport) as client:
                    response = client.post(f"{self.base_url}/chat/completions", headers=headers, json=payload)
                    response.raise_for_status()
                    body = response.json()
                    text = body["choices"][0]["message"]["content"]
                    usage = body.get("usage") or {}
                    return ModelReply(text=str(text), prompt_tokens=int(usage.get("prompt_tokens", 0)),
                                      completion_tokens=int(usage.get("completion_tokens", 0)),
                                      total_tokens=int(usage.get("total_tokens", 0)))
            except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as exc:
                last = exc
                if attempt + 1 == self.max_retries:
                    break
        raise RuntimeError(f"sub2api unavailable after {self.max_retries} attempts") from last

    def complete(self, prompt: str, *, system: str | None = None,
                 temperature: float = 0.0, max_tokens: int = 1200) -> ModelReply:
        messages = ([{"role": "system", "content": system}] if system else [])
        messages.append({"role": "user", "content": prompt})
        return self._request(messages, temperature=temperature, max_tokens=max_tokens)

    def cost(self, reply: ModelReply) -> float:
        return ((reply.prompt_tokens * self.input_price_per_million +
                 reply.completion_tokens * self.output_price_per_million) / 1_000_000)

    def propose(self, context: dict[str, Any]) -> tuple[dict[str, Any], int, float]:
        prompt = json.dumps(context, sort_keys=True, ensure_ascii=False)
        reply = self.complete(
            "Return JSON only with keys operations (array) and rationale (string). "
            "Use at most 3 legal patch operations; never mention or request sealed data.\n" + prompt,
            system="You are a governed workflow patch proposer. Output only safe, auditable JSON.",
        )
        parsed = json.loads(reply.text)
        return parsed, reply.total_tokens, self.cost(reply)


def load_sub2api_key(*, env_path: str | Path = "/home/ubuntu/.tryon-prod.env") -> str:
    """Load only SUB2API_KEY, without exposing any other env-file material."""
    value = os.environ.get("SUB2API_KEY")
    if value:
        return value
    path = Path(env_path)
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if line.startswith("SUB2API_KEY="):
                return line.rstrip("\n").split("=", 1)[1].strip().strip("'\"")
    raise RuntimeError("SUB2API_KEY is not set")


def key_available(*, env_path: str | Path = "/home/ubuntu/.tryon-prod.env") -> bool:
    try:
        return bool(load_sub2api_key(env_path=env_path))
    except (OSError, RuntimeError):
        return False
