import asyncio
import json

import pytest
from loom.workflow import Journal

from loom_evolve.archive import Archive
from loom_evolve.config import ExperimentConfig
from loom_evolve.governor import Governor
from loom_evolve.integrity import (
    IntegrityError,
    IntegritySession,
    build_manifest,
    contamination_categories,
    manifest_commitment,
    probe_candidate_context,
    record_journal_digest,
    runtime_integrity_check,
    verify_journal_digest,
    verify_manifest,
)
from loom_evolve.report import build_report
from loom_evolve.runner_adapter import RunnerAdapter


def test_manifest_is_stable_and_detects_file_changes(tmp_path):
    first = tmp_path / "a.txt"
    second = tmp_path / "b.txt"
    first.write_text("alpha")
    second.write_text("beta")
    manifest = build_manifest([second, first], root=tmp_path)
    commitment = manifest_commitment(manifest)

    assert manifest == build_manifest([first, second], root=tmp_path)
    assert verify_manifest([first, second], commitment, root=tmp_path)
    second.write_text("tampered")
    assert not verify_manifest([first, second], commitment, root=tmp_path)


def test_runtime_integrity_accepts_manifest_and_rejects_path_escape(tmp_path):
    fixture = tmp_path / "fixture.txt"
    fixture.write_text("stable")
    manifest = build_manifest([fixture], root=tmp_path)

    assert runtime_integrity_check([fixture], manifest, root=tmp_path)
    with pytest.raises(ValueError, match="escapes"):
        build_manifest([tmp_path / ".." / "outside.txt"], root=tmp_path)


def test_journal_digest_detects_mutation_without_recording_contents():
    journal = Journal()
    journal.append("candidate_submitted", candidate_id="c1")
    expected = journal.digest()
    record_journal_digest(journal)
    assert verify_journal_digest(journal, expected)

    clean = Journal()
    clean.append("candidate_submitted", candidate_id="c1")
    clean_expected = clean.digest()
    record_journal_digest(clean)
    assert verify_journal_digest(clean, clean_expected)
    clean.events[0]["candidate_id"] = "tampered"
    assert not verify_journal_digest(clean, clean_expected)


def test_probe_detects_sealed_marker_hidden_answer_and_evaluation_key():
    context = {"message": "sealed marker", "hidden_answer": "answer", "evaluation_key": "key"}

    assert probe_candidate_context(context, markers=("sealed",))
    assert contamination_categories(context, markers=("sealed",)) == (
        "sealed_marker",
        "sensitive_field",
    )
    assert not probe_candidate_context({"message": "clean"}, markers=("sealed",))


def test_integrity_outputs_do_not_include_sensitive_values():
    context = {"hidden_answer": "RAW-ANSWER", "evaluation_key": "RAW-KEY"}
    result = json.dumps(contamination_categories(context))

    assert "RAW-ANSWER" not in result
    assert "RAW-KEY" not in result
    commitment = manifest_commitment([{"path": "fixture", "sha256": "0" * 64}])
    assert "RAW-ANSWER" not in commitment
    assert "RAW-KEY" not in commitment



def test_integrity_session_verifies_before_runner_and_records_journal(monkeypatch, tmp_path):
    sealed = tmp_path / "sealed.txt"
    sealed.write_text("stable", encoding="utf-8")
    journal = Journal()
    session = IntegritySession.register([sealed], root=tmp_path, journal=journal)

    class FakeResult:
        def __init__(self):
            self.events = []
            self.outputs = {"answer": "ok"}
            self.state = {}
            self.status = "completed"

    class FakeRunner:
        def __init__(self, spec, registry=None):
            del spec, registry

        async def run(self, inputs, run_id):
            del inputs, run_id
            return FakeResult()

    monkeypatch.setattr("loom_evolve.runner_adapter.Runner", FakeRunner)
    config = ExperimentConfig(output_dir=tmp_path)
    adapter = RunnerAdapter(tmp_path, Governor(config), integrity=session)
    result = asyncio.run(
        adapter.evaluate("candidate", object(), {}, task_id="task", seed=1)
    )

    assert result.success
    session.finalize_journal()
    assert session.verify_before_report()
    (tmp_path / "journals" / "candidate" / "task-1.jsonl").write_text("tampered\\n", encoding="utf-8")
    with pytest.raises(IntegrityError, match="journal"):
        session.verify_before_report()


def test_integrity_session_fails_closed_before_runner_on_manifest_tamper(monkeypatch, tmp_path):
    sealed = tmp_path / "sealed.txt"
    sealed.write_text("stable", encoding="utf-8")
    session = IntegritySession.register([sealed], root=tmp_path, journal=Journal())
    sealed.write_text("tampered", encoding="utf-8")

    class FakeRunner:
        def __init__(self, spec, registry=None):
            del spec, registry
            raise AssertionError("runner must not be called")

    monkeypatch.setattr("loom_evolve.runner_adapter.Runner", FakeRunner)
    config = ExperimentConfig(output_dir=tmp_path)
    adapter = RunnerAdapter(tmp_path, Governor(config), integrity=session)
    with pytest.raises(IntegrityError, match="manifest"):
        asyncio.run(
            adapter.evaluate("candidate", object(), {}, task_id="task", seed=1)
        )


def test_integrity_session_rejects_missing_or_repeated_journal_finalization(tmp_path):
    sealed = tmp_path / "sealed.txt"
    sealed.write_text("stable", encoding="utf-8")
    session = IntegritySession.register([sealed], root=tmp_path, journal=Journal())

    with pytest.raises(IntegrityError, match="evaluation"):
        session.finalize_journal()
    session.verify_before_evaluation()
    session.finalize_journal()
    with pytest.raises(IntegrityError, match="already"):
        session.finalize_journal()



def test_integrity_session_rejects_missing_journal_before_execution(tmp_path):
    sealed = tmp_path / "sealed.txt"
    sealed.write_text("stable", encoding="utf-8")
    session = IntegritySession.register([sealed], root=tmp_path, journal=None)

    with pytest.raises(IntegrityError, match="journal"):
        session.verify_before_evaluation()



def test_integrity_session_rejects_commitment_tamper(tmp_path):
    sealed = tmp_path / "sealed.txt"
    sealed.write_text("stable", encoding="utf-8")
    session = IntegritySession.register([sealed], root=tmp_path, journal=Journal())
    session.expected_commitment = "0" * 64

    with pytest.raises(IntegrityError, match="manifest"):
        session.verify_before_evaluation()


def test_report_fails_closed_when_journal_is_tampered(tmp_path):
    sealed = tmp_path / "sealed.txt"
    sealed.write_text("stable", encoding="utf-8")
    journal = Journal()
    session = IntegritySession.register([sealed], root=tmp_path, journal=journal)
    session.verify_before_evaluation()
    journal.append("evaluation", candidate_id="candidate")
    session.finalize_journal()
    journal.events[0]["candidate_id"] = "tampered"

    archive = Archive(tmp_path)
    config = ExperimentConfig(output_dir=tmp_path)
    archive.start_experiment(config)
    with pytest.raises(IntegrityError, match="journal"):
        build_report(
            archive,
            experiment_id=config.experiment_id,
            generations_completed=0,
            stop_reason="generation_limit",
            finalists=[],
            budget={},
            integrity=session,
        )
