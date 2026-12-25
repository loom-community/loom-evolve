"""R2 append-only checkpoint ledger. Unsettled calls retain their full reservation."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any


class LedgerError(RuntimeError):
    pass


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def encode(row):
    return json.dumps(row, sort_keys=True, separators=(",", ":"))


class Ledger:
    def __init__(self, root: Path, *, calls: int | None = None, cost: float | None = None, group_calls: int | None = None):
        # Budget caps are optional: omit a cap for record-only (unlimited) accounting;
        # pass a cap to enforce it as a hard gate.
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        self.path = root / "ledger.jsonl"
        self._limits = {"group_calls": group_calls, "calls": calls, "cost": cost}
        self.locks: dict[str, Any] = {}

    @contextmanager
    def _locked(self, name: str):
        with (
            self.locks.setdefault(name, threading.Lock()),
            (self.root / (name + ".lock")).open("a") as f,
        ):
            fcntl.flock(f, fcntl.LOCK_EX)
            yield

    def _state(self):
        previous = "0" * 64
        latest: dict[str, dict[str, Any]] = {}
        self._line_count = 0
        if self.path.exists():
            for line in self.path.read_text().splitlines():
                self._line_count += 1
                row = json.loads(line)
                checksum = row.pop("hash")
                if checksum != digest(previous + encode(row)):
                    raise LedgerError("ledger tamper detected")
                previous = checksum
                latest[row["key"]] = row
        complete = {k: r for k, r in latest.items() if r["type"] == "complete"}
        return previous, list(latest.values()), complete

    def _append(self, previous, row):
        with self.path.open("a") as f:
            f.write(encode({**row, "hash": digest(previous + encode(row))}) + "\n")
            f.flush()
            os.fsync(f.fileno())

    def call(self, key: str, prompt: str, max_tokens: int, client: Any) -> dict[str, Any]:
        group = "/".join(key.split("/")[:2])
        request = digest(encode([prompt, max_tokens]))
        with self._locked(digest(key)):
            with self._locked("ledger"):
                previous, rows, complete = self._state()
                if key in complete:
                    if request != complete[key]["request"]:
                        raise LedgerError("request mismatch")
                    return complete[key]["result"]
                if client is None:
                    raise LedgerError("missing checkpoint")
                upper = max(1, len(prompt.encode()) // 4) + 64
                reserve = (upper * 20 + max_tokens * 120) / 1e6
                if (
                    max_tokens < 1
                    or upper + max_tokens > 20000
                    or (self._limits["calls"] is not None and len(rows) >= self._limits["calls"])
                    or (self._limits["group_calls"] is not None and sum(r["group"] == group for r in rows) >= self._limits["group_calls"])
                    or (self._limits["cost"] is not None and sum(r["cost"] for r in rows) + reserve > self._limits["cost"])
                ):
                    raise LedgerError("budget exhausted")
                entry = {
                    "id": self._line_count,
                    "key": key,
                    "group": group,
                    "request": request,
                    "type": "reserve",
                    "cost": reserve,
                }
                self._append(previous, entry)
            start = time.monotonic()
            try:
                reply = client.complete(prompt, max_tokens=max_tokens)
            except Exception as error:
                cause = error.__cause__ or error
                status = getattr(getattr(cause, "response", None), "status_code", None)
                raise LedgerError(f"{type(cause).__name__} status={status}") from None
            wall = time.monotonic() - start
            a, b = reply.prompt_tokens, reply.completion_tokens
            if a <= 0 or b < 0 or reply.total_tokens != a + b:
                raise LedgerError("invalid usage")
            cost = (20 * a + 120 * b) / 1e6
            result = {
                "text": reply.text,
                "wall_s": wall,
                "tokens": a + b,
                "input_tokens": a,
                "output_tokens": b,
                "cost": cost,
            }
            valid = wall <= 120 and a + b <= 20000
            with self._locked("ledger"):
                self._append(
                    self._state()[0],
                    {
                        **entry,
                        "type": "complete" if valid else "violation",
                        "result": result,
                        "cost": cost,
                    },
                )
            if not valid:
                raise LedgerError("run gate")
            return result

    def totals(self):
        with self._locked("ledger"):
            _, rows, complete = self._state()
            return {
                "calls": len(rows),
                "completed": len(complete),
                "cost": round(sum(r["cost"] for r in rows), 6),
                "tokens": sum(r.get("result", {}).get("tokens", 0) for r in rows),
            }
