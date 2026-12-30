"""Append-only SQLite lineage archive."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .config import ExperimentConfig
from .genotype import Candidate

_SCHEMA = """
CREATE TABLE IF NOT EXISTS experiments(
 id TEXT PRIMARY KEY, config_json TEXT NOT NULL, config_hash TEXT NOT NULL,
 started_at TEXT NOT NULL, ended_at TEXT, status TEXT NOT NULL, budget_cap_json TEXT NOT NULL,
 sealed_commitment TEXT, sealed_verified INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS candidates(
 row_id INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL, experiment_id TEXT NOT NULL,
 parent_ids_json TEXT NOT NULL, patch_json TEXT NOT NULL, rationale TEXT NOT NULL,
 proposer TEXT NOT NULL, spec_json TEXT NOT NULL, harness_json TEXT NOT NULL,
 generation INTEGER NOT NULL, created_at TEXT NOT NULL, status TEXT NOT NULL,
 proposal_mode TEXT, rejection_reason TEXT, proposal_tokens INTEGER, proposal_cost REAL);
CREATE INDEX IF NOT EXISTS candidates_id ON candidates(id);
CREATE TABLE IF NOT EXISTS evaluations(
 id INTEGER PRIMARY KEY AUTOINCREMENT, candidate_id TEXT NOT NULL, arm TEXT NOT NULL DEFAULT '', split TEXT NOT NULL,
 task_id TEXT NOT NULL, seed INTEGER NOT NULL, success INTEGER NOT NULL, score REAL NOT NULL,
 tokens INTEGER NOT NULL, cost REAL NOT NULL, steps INTEGER NOT NULL, wall_s REAL NOT NULL,
 violations_json TEXT NOT NULL, journal_ref TEXT, journal_sha256 TEXT);
CREATE TABLE IF NOT EXISTS promotions(
 id INTEGER PRIMARY KEY AUTOINCREMENT, candidate_id TEXT NOT NULL, decided_by TEXT NOT NULL,
 decision TEXT NOT NULL, note TEXT NOT NULL, decided_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS proposals(
 id INTEGER PRIMARY KEY AUTOINCREMENT, experiment_id TEXT NOT NULL, mode TEXT NOT NULL,
 parent_ids_json TEXT NOT NULL, patch_json TEXT NOT NULL, proposer TEXT NOT NULL,
 rationale TEXT NOT NULL, created_at TEXT NOT NULL, status TEXT NOT NULL,
 rejection_reason TEXT, tokens INTEGER NOT NULL, cost REAL NOT NULL);
"""


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _now() -> str:
    return datetime.now(UTC).isoformat()


class Archive:
    def __init__(self, output_dir: str | Path):
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        (self.output_dir / "journals").mkdir(exist_ok=True)
        self.path = self.output_dir / "archive.sqlite"
        with self.connect() as connection:
            connection.executescript(_SCHEMA)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
            connection.commit()
        finally:
            connection.close()

    def start_experiment(self, config: ExperimentConfig) -> None:
        payload = config.archive_json()
        encoded = _json(payload)
        with self.connect() as connection:
            connection.execute(
                """INSERT INTO experiments(id,config_json,config_hash,started_at,ended_at,status,
                budget_cap_json,sealed_commitment,sealed_verified) VALUES(?,?,?,?,?,?,?,?,?)""",
                (config.experiment_id, encoded, hashlib.sha256(encoded.encode()).hexdigest(), _now(), None,
                 "running", _json({"cost": config.budget_cost_cap, "task_runs": config.task_run_cap}),
                 None, 0),
            )
        (self.output_dir / "config.json").write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")

    def record_sealed_commitment(self, experiment_id: str, commitment: str) -> None:
        if len(commitment) != 64 or any(char not in "0123456789abcdef" for char in commitment):
            raise ValueError("sealed commitment must be a sha256 hex digest")
        with self.connect() as connection:
            connection.execute(
                "UPDATE experiments SET sealed_commitment=?, sealed_verified=0 WHERE id=?",
                (commitment, experiment_id),
            )

    def verify_sealed_commitment(self, experiment_id: str, commitment: str) -> bool:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT sealed_commitment FROM experiments WHERE id=?", (experiment_id,)
            ).fetchone()
            verified = bool(row and row[0] == commitment)
            connection.execute(
                "UPDATE experiments SET sealed_verified=? WHERE id=?", (int(verified), experiment_id)
            )
        return verified

    def finish_experiment(self, experiment_id: str, status: str) -> None:
        with self.connect() as connection:
            connection.execute(
                "UPDATE experiments SET ended_at=?, status=? WHERE id=?",
                (_now(), status, experiment_id),
            )

    def record_candidate(self, experiment_id: str, candidate: Candidate, status: str = "proposed",
                         *, proposal_mode: str | None = None, rejection_reason: str | None = None,
                         proposal_tokens: int | None = None, proposal_cost: float | None = None) -> None:
        patch = [op.model_dump(mode="json") for op in candidate.patch]
        if candidate.edit_declarations:
            patch.append({"edit_declarations": [item.__dict__ for item in candidate.edit_declarations]})
        with self.connect() as connection:
            connection.execute(
                """INSERT INTO candidates(id,experiment_id,parent_ids_json,patch_json,rationale,proposer,
                spec_json,harness_json,generation,created_at,status,proposal_mode,rejection_reason,
                proposal_tokens,proposal_cost) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (candidate.candidate_id, experiment_id, _json(candidate.parent_ids), _json(patch),
                 candidate.rationale, candidate.proposer,
                 candidate.spec.model_dump_json(by_alias=True), _json(candidate.harness),
                 candidate.generation, _now(), status, proposal_mode, rejection_reason,
                 proposal_tokens, proposal_cost),
            )

    def record_status(self, experiment_id: str, candidate: Candidate, status: str) -> None:
        """Append a status event rather than destroying candidate history."""
        self.record_candidate(experiment_id, candidate, status)

    def exists(self, candidate_id: str) -> bool:
        with self.connect() as connection:
            return connection.execute("SELECT 1 FROM candidates WHERE id=? LIMIT 1", (candidate_id,)).fetchone() is not None

    def evaluation(self, candidate_id: str, *, arm: str = "", split: str, task_id: str, seed: int) -> dict[str, Any] | None:
        """Return an existing checkpoint row for an exact evaluation key."""
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM evaluations WHERE candidate_id=? AND arm=? AND split=? AND task_id=? AND seed=? "
                "ORDER BY id DESC LIMIT 1", (candidate_id, arm, split, task_id, seed)
            ).fetchone()
        return dict(row) if row else None

    def candidate_ids(self) -> set[str]:
        with self.connect() as connection:
            return {row[0] for row in connection.execute("SELECT DISTINCT id FROM candidates")}

    def record_evaluation(self, candidate_id: str, *, arm: str = "", split: str, task_id: str, seed: int,
                          success: bool, score: float, tokens: int = 0, cost: float = 0,
                          steps: int = 0, wall_s: float = 0, violations: list[str] | None = None,
                          journal_ref: str | None = None) -> None:
        digest = None
        if journal_ref:
            path = (self.output_dir / journal_ref).resolve()
            root = self.output_dir.resolve()
            if root not in path.parents:
                raise ValueError("journal_ref escapes experiment directory")
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
        with self.connect() as connection:
            connection.execute(
                """INSERT INTO evaluations(candidate_id,arm,split,task_id,seed,success,score,tokens,cost,
                steps,wall_s,violations_json,journal_ref,journal_sha256) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (candidate_id, arm, split, task_id, seed, int(success), score, tokens, cost, steps,
                 wall_s, _json(violations or []), journal_ref, digest),
            )

    def verify_journals(self, candidate_id: str | None = None) -> bool:
        query = "SELECT journal_ref,journal_sha256 FROM evaluations WHERE journal_ref IS NOT NULL"
        params: tuple[str, ...] = ()
        if candidate_id is not None:
            query += " AND candidate_id=?"
            params = (candidate_id,)
        with self.connect() as connection:
            rows = connection.execute(query, params).fetchall()
        for reference, expected in rows:
            path = (self.output_dir / reference).resolve()
            if self.output_dir.resolve() not in path.parents or not path.is_file():
                return False
            if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                return False
        return True

    def record_proposal(self, experiment_id: str, *, mode: str, parent_ids: tuple[str, ...],
                        patch: list[dict[str, Any]], proposer: str, rationale: str,
                        created_at: str, status: str, rejection_reason: str | None = None,
                        tokens: int = 0, cost: float = 0.0,
                        edit_declarations: object = ()) -> None:
        patch_payload = [
            *patch,
            {"edit_declarations": edit_declarations},
        ]
        with self.connect() as connection:
            connection.execute(
                """INSERT INTO proposals(experiment_id,mode,parent_ids_json,patch_json,proposer,
                rationale,created_at,status,rejection_reason,tokens,cost) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (experiment_id, mode, _json(parent_ids), _json(patch_payload), proposer, rationale,
                 created_at, status, rejection_reason, tokens, cost),
            )

    def proposal_stats(self) -> dict[str, dict[str, Any]]:
        result: dict[str, dict[str, Any]] = {}
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT mode,status,rejection_reason,COUNT(*) AS count FROM proposals GROUP BY mode,status,rejection_reason"
            ).fetchall()
        for row in rows:
            item = result.setdefault(row["mode"], {"proposed": 0, "valid": 0, "rejected": 0, "reasons": {}})
            count = row["count"]
            item["proposed"] += count
            if row["status"] == "valid":
                item["valid"] += count
            else:
                item["rejected"] += count
                reason = row["rejection_reason"] or "unknown"
                item["reasons"][reason] = item["reasons"].get(reason, 0) + count
        return result

    def decide_promotion(self, candidate_id: str, *, decided_by: str, approved: bool, note: str = "") -> None:
        if not decided_by.strip():
            raise ValueError("an identified human approver is required")
        with self.connect() as connection:
            connection.execute(
                "INSERT INTO promotions(candidate_id,decided_by,decision,note,decided_at) VALUES(?,?,?,?,?)",
                (candidate_id, decided_by, "approved" if approved else "rejected", note, _now()),
            )

    def rows(self, table: str) -> list[dict[str, Any]]:
        if table not in {"experiments", "candidates", "evaluations", "promotions", "proposals"}:
            raise ValueError("unknown table")
        with self.connect() as connection:
            return [dict(row) for row in connection.execute(f"SELECT * FROM {table}")]
