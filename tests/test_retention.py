from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from loom_evolve import RetentionEntry, RetentionPolicy

NOW = datetime(2026, 12, 31, 12, tzinfo=UTC)
NEW_YORK = ZoneInfo("America/New_York")


class FalsyDatetime(datetime):
    """Aware datetime whose truthiness is False (must still be honored)."""

    def __bool__(self) -> bool:
        return False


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


def test_expiry_uses_elapsed_time_across_spring_dst_transition():
    created = datetime(2024, 3, 10, 1, 30, tzinfo=NEW_YORK)  # 06:30Z (EST)
    record = RetentionEntry("x", None, created)
    policy = RetentionPolicy(max_entries=1, max_age=timedelta(hours=1))

    # 03:00 EDT (07:00Z) is only 30 real minutes after 01:30 EST.
    result = policy.prune([record], now=datetime(2024, 3, 10, 3, 0, tzinfo=NEW_YORK))
    assert result.expired == ()
    assert result.retained == (record,)

    # 03:30 EDT (07:30Z) is exactly 60 real minutes after 01:30 EST.
    result = policy.prune([record], now=datetime(2024, 3, 10, 3, 30, tzinfo=NEW_YORK))
    assert result.expired == ("x",)


def test_one_day_expiry_across_spring_dst_waits_real_24_hours():
    created = datetime(2024, 3, 9, 12, 0, tzinfo=NEW_YORK)  # 17:00Z (EST)
    record = RetentionEntry("x", None, created)
    policy = RetentionPolicy(max_entries=1, max_age=timedelta(days=1))

    # 2024-03-10 16:30Z is 23.5 real hours later, not yet a full day.
    result = policy.prune([record], now=datetime(2024, 3, 10, 16, 30, tzinfo=UTC))
    assert result.expired == ()

    # 2024-03-10 17:00Z is exactly 24 real hours later.
    result = policy.prune([record], now=datetime(2024, 3, 10, 17, 0, tzinfo=UTC))
    assert result.expired == ("x",)


def test_one_day_expiry_across_fall_dst_expires_at_real_24_hours():
    created = datetime(2026, 10, 31, 12, 0, tzinfo=NEW_YORK)  # 16:00Z (EDT)
    record = RetentionEntry("x", None, created)
    policy = RetentionPolicy(max_entries=1, max_age=timedelta(days=1))

    # 2026-11-01 16:00Z is exactly 24 real hours later (11:00 EST).
    result = policy.prune([record], now=datetime(2026, 11, 1, 16, 0, tzinfo=UTC))
    assert result.expired == ("x",)


def test_eviction_orders_fold_timestamps_by_real_instant():
    created = datetime(2024, 11, 3, 0, 30, tzinfo=NEW_YORK)
    records = [
        RetentionEntry(
            "zeta", None, created, last_used_at=datetime(2024, 11, 3, 1, 30, tzinfo=NEW_YORK)
        ),  # fold=0, 05:30Z (EDT)
        RetentionEntry(
            "alpha",
            None,
            created,
            last_used_at=datetime(2024, 11, 3, 1, 30, tzinfo=NEW_YORK, fold=1),
        ),  # fold=1, 06:30Z (EST)
    ]

    result = RetentionPolicy(max_entries=1).prune(
        records, now=datetime(2024, 11, 3, 7, 0, tzinfo=UTC)
    )

    assert result.evicted == ("zeta",)
    assert [record.key for record in result.retained] == ["alpha"]


def test_eviction_prefers_newer_instant_over_earlier_wall_time():
    created = datetime(2024, 11, 3, 0, 30, tzinfo=NEW_YORK)
    records = [
        RetentionEntry(
            "a", None, created, last_used_at=datetime(2024, 11, 3, 1, 30, tzinfo=NEW_YORK)
        ),  # 05:30Z (EDT)
        RetentionEntry(
            "b",
            None,
            created,
            last_used_at=datetime(2024, 11, 3, 1, 15, tzinfo=NEW_YORK, fold=1),
        ),  # 06:15Z (EST), newer despite the earlier wall time
    ]

    result = RetentionPolicy(max_entries=1).prune(
        records, now=datetime(2024, 11, 3, 7, 0, tzinfo=UTC)
    )

    assert result.evicted == ("a",)
    assert [record.key for record in result.retained] == ["b"]


def test_max_age_and_datetime_boundaries_do_not_overflow():
    record = RetentionEntry("x", None, NOW)
    result = RetentionPolicy(max_entries=1, max_age=timedelta.max).prune([record], now=NOW)
    assert result.expired == ()
    assert result.retained == (record,)

    latest = datetime.max.replace(tzinfo=UTC)
    result = RetentionPolicy(max_entries=1, max_age=timedelta(seconds=1)).prune(
        [RetentionEntry("x", None, latest)], now=latest
    )
    assert result.expired == ()

    earliest = datetime.min.replace(tzinfo=UTC)
    result = RetentionPolicy(max_entries=1, max_age=timedelta.max).prune(
        [RetentionEntry("x", None, earliest)], now=NOW
    )
    assert result.expired == ()


def test_output_order_is_independent_of_input_iteration_order():
    records = [
        RetentionEntry("delta", None, NOW - timedelta(days=40)),
        RetentionEntry("alpha", None, NOW - timedelta(days=1)),
        RetentionEntry("gamma", None, NOW - timedelta(days=40)),
        RetentionEntry("beta", None, NOW - timedelta(days=2)),
        RetentionEntry("epsilon", None, NOW - timedelta(days=3)),
    ]
    policy = RetentionPolicy(max_entries=2, max_age=timedelta(days=30))

    expected = policy.prune(sorted(records, key=lambda record: record.key), now=NOW)
    assert expected.expired == ("delta", "gamma")
    assert expected.evicted == ("epsilon",)
    # retained uses the same (last-used instant, key) order as evicted.
    assert [record.key for record in expected.retained] == ["beta", "alpha"]

    for ordered in (records, list(reversed(records)), set(records)):
        assert policy.prune(ordered, now=NOW) == expected


def test_retained_order_is_deterministic_for_equal_timestamps():
    records = {RetentionEntry(key, None, NOW) for key in ("alpha", "beta", "gamma", "delta")}

    result = RetentionPolicy(max_entries=4).prune(records, now=NOW)

    assert [record.key for record in result.retained] == ["alpha", "beta", "delta", "gamma"]


def test_explicit_falsy_now_is_honored():
    falsy_now = FalsyDatetime(2099, 1, 1, tzinfo=UTC)
    record = RetentionEntry("x", None, falsy_now - timedelta(days=40))

    result = RetentionPolicy(max_entries=1, max_age=timedelta(days=30)).prune(
        [record], now=falsy_now
    )

    assert result.expired == ("x",)


def test_falsy_last_used_at_is_honored_for_eviction():
    created = NOW - timedelta(days=10)
    records = [
        RetentionEntry(
            "keep", None, created, last_used_at=FalsyDatetime(2026, 12, 31, 12, tzinfo=UTC)
        ),
        RetentionEntry("drop", None, created, last_used_at=NOW - timedelta(days=1)),
    ]

    result = RetentionPolicy(max_entries=1).prune(records, now=NOW)

    assert result.evicted == ("drop",)
    assert [record.key for record in result.retained] == ["keep"]
