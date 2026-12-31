from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from loom_evolve import RetentionEntry, RetentionPolicy

NOW = datetime(2026, 12, 31, 12, tzinfo=UTC)


def entry(key: str, age_days: int, *, constitutional: bool = False) -> RetentionEntry:
    return RetentionEntry(
        key=key,
        value={"key": key},
        created_at=NOW - timedelta(days=age_days),
        constitutional=constitutional,
    )


def test_prune_expires_old_entries_and_evicts_oldest_live_entries():
    records = [entry("expired", 40), entry("old-live", 3), entry("middle", 2), entry("new", 1)]

    result = RetentionPolicy(max_entries=2, max_age=timedelta(days=30)).prune(
        records, now=NOW
    )

    assert [record.key for record in result.retained] == ["middle", "new"]
    assert result.expired == ("expired",)
    assert result.evicted == ("old-live",)
    assert not result.capacity_exceeded


def test_prune_uses_last_use_and_key_for_deterministic_eviction():
    created = NOW - timedelta(days=1)
    records = [
        RetentionEntry("zeta", None, created, last_used_at=NOW - timedelta(hours=2)),
        RetentionEntry("alpha", None, created, last_used_at=NOW - timedelta(hours=2)),
        RetentionEntry("recent", None, created, last_used_at=NOW),
    ]

    result = RetentionPolicy(max_entries=2).prune(records, now=NOW)

    assert result.evicted == ("alpha",)
    assert [record.key for record in result.retained] == ["zeta", "recent"]


def test_prune_preserves_constitutional_entries_even_when_expired_or_over_capacity():
    records = [
        entry("constitutional-old", 40, constitutional=True),
        entry("constitutional-new", 1, constitutional=True),
        entry("old-live", 3),
    ]

    result = RetentionPolicy(max_entries=1, max_age=timedelta(days=30)).prune(
        records, now=NOW
    )

    assert [record.key for record in result.retained] == [
        "constitutional-old",
        "constitutional-new",
    ]
    assert result.expired == ()
    assert result.evicted == ("old-live",)
    assert result.capacity_exceeded


def test_prune_rejects_duplicate_keys_and_naive_timestamps():
    policy = RetentionPolicy(max_entries=2)
    with pytest.raises(ValueError, match="duplicate retention key"):
        policy.prune([entry("same", 0), entry("same", 0)], now=NOW)

    naive = RetentionEntry("naive", None, datetime(2026, 12, 31))
    with pytest.raises(ValueError, match="timezone-aware"):
        policy.prune([naive], now=NOW)


def test_policy_rejects_invalid_limits():
    with pytest.raises(ValueError, match="positive integer"):
        RetentionPolicy(max_entries=1.5)
    with pytest.raises(ValueError, match="must not be negative"):
        RetentionPolicy(max_entries=1, max_age=timedelta(days=-1))
