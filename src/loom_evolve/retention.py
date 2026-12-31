"""Bounded, expiry-aware retention for opt-in self-improvement state."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any


@dataclass(frozen=True)
class RetentionEntry:
    """One retained rule or memory value.

    Constitutional entries are protected from both expiry and capacity eviction.
    """

    key: str
    value: Any
    created_at: datetime
    constitutional: bool = False
    last_used_at: datetime | None = None


@dataclass(frozen=True)
class RetentionResult:
    """The retained entries and auditable reasons for removals."""

    retained: tuple[RetentionEntry, ...]
    expired: tuple[str, ...]
    evicted: tuple[str, ...]
    capacity_exceeded: bool


@dataclass(frozen=True)
class RetentionPolicy:
    """Apply deterministic age and count limits without deleting protected state."""

    max_entries: int
    max_age: timedelta | None = None

    def __post_init__(self) -> None:
        if (
            isinstance(self.max_entries, bool)
            or not isinstance(self.max_entries, int)
            or self.max_entries < 1
        ):
            raise ValueError("max_entries must be a positive integer")
        if self.max_age is not None:
            if not isinstance(self.max_age, timedelta):
                raise ValueError("max_age must be a timedelta")
            if self.max_age < timedelta(0):
                raise ValueError("max_age must not be negative")

    def prune(
        self,
        entries: Iterable[RetentionEntry],
        *,
        now: datetime | None = None,
    ) -> RetentionResult:
        """Return a bounded view, preserving constitutional entries exactly.

        Expiration uses ``created_at`` and capacity eviction uses the least
        recently used timestamp, falling back to ``created_at``. Ties use the
        entry key for deterministic results. Protected entries may cause
        ``capacity_exceeded`` when they alone exceed ``max_entries``; they are
        never silently removed.
        """
        current = now or datetime.now(UTC)
        _require_aware(current)
        records = tuple(entries)
        seen: set[str] = set()
        for record in records:
            if record.key in seen:
                raise ValueError(f"duplicate retention key: {record.key}")
            seen.add(record.key)
            _require_aware(record.created_at)
            if record.last_used_at is not None:
                _require_aware(record.last_used_at)

        live: list[RetentionEntry] = []
        expired: list[str] = []
        for record in records:
            is_expired = (
                self.max_age is not None
                and record.created_at + self.max_age <= current
            )
            if is_expired and not record.constitutional:
                expired.append(record.key)
            else:
                live.append(record)

        remove_count = max(0, len(live) - self.max_entries)
        candidates = sorted(
            (record for record in live if not record.constitutional),
            key=lambda record: (record.last_used_at or record.created_at, record.key),
        )
        evicted_keys = {record.key for record in candidates[:remove_count]}
        evicted = tuple(record.key for record in candidates[:remove_count])
        retained = tuple(record for record in live if record.key not in evicted_keys)
        return RetentionResult(
            retained=retained,
            expired=tuple(expired),
            evicted=evicted,
            capacity_exceeded=len(retained) > self.max_entries,
        )


def _require_aware(timestamp: datetime) -> None:
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise ValueError("retention timestamps must be timezone-aware")
