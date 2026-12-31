from __future__ import annotations

import pytest
from test_m1 import candidate, config

from loom_evolve import Archive, cli


def _recorded_candidate(tmp_path, *, status: str = "evaluated"):
    archive = Archive(tmp_path)
    archive.start_experiment(config(tmp_path))
    value = candidate()
    archive.record_candidate(config(tmp_path).experiment_id, value, status=status)
    return value


def _promote(tmp_path, candidate_id: str, *, note: str = "") -> int:
    return cli.main([
        "promote", str(tmp_path), candidate_id,
        "--by", "named-human", "--note", note,
    ])


@pytest.mark.parametrize(
    ("candidate_status", "candidate_id", "message"),
    [
        (None, "unknown", "unknown candidate"),
        ("evaluated", None, "no recorded finalist"),
        ("finalist", "unknown", "unknown candidate"),
    ],
    ids=["unknown-candidate", "evaluated-not-finalist", "unknown-with-finalist"],
)
def test_promote_rejects_non_finalists_without_writing_approval(
    tmp_path, capsys, candidate_status, candidate_id, message
):
    value = (
        _recorded_candidate(tmp_path, status=candidate_status)
        if candidate_status is not None else None
    )
    archive = Archive(tmp_path)
    if value is None:
        archive.start_experiment(config(tmp_path))
    else:
        candidate_id = candidate_id or value.candidate_id
    promotions = archive.rows("promotions")

    assert _promote(tmp_path, candidate_id) == 1
    assert message in capsys.readouterr().err
    assert archive.rows("promotions") == promotions


def test_promote_rejects_missing_archive_without_creating_output(tmp_path, capsys):
    experiment_dir = tmp_path / "missing"

    assert _promote(experiment_dir, "unknown") == 1
    assert "archive.sqlite" in capsys.readouterr().err
    assert not experiment_dir.exists()


@pytest.mark.parametrize("note", ["", "reviewed locally"], ids=["default-note", "custom-note"])
def test_promote_records_finalist_approval(tmp_path, capsys, note):
    value = _recorded_candidate(tmp_path, status="finalist")

    assert _promote(tmp_path, value.candidate_id, note=note) == 0
    assert capsys.readouterr().out == "approval recorded; no deployment was performed\n"
    promotions = Archive(tmp_path).rows("promotions")
    assert len(promotions) == 1
    assert promotions[0]["candidate_id"] == value.candidate_id
    assert promotions[0]["decided_by"] == "named-human"
    assert promotions[0]["decision"] == "approved"
    assert promotions[0]["note"] == note


def test_promote_requires_named_approver(tmp_path):
    value = _recorded_candidate(tmp_path, status="finalist")

    with pytest.raises(SystemExit) as exc_info:
        cli.main(["promote", str(tmp_path), value.candidate_id])

    assert exc_info.value.code == 2
    assert Archive(tmp_path).rows("promotions") == []
