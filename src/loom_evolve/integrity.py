"""Deterministic integrity primitives for sealed evaluation runs."""
from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from copy import copy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_DEFAULT_SENSITIVE_FIELDS = frozenset(
    {"sealed", "sealed_marker", "hidden_answer", "evaluation_key", "answer_key"}
)


class IntegrityError(RuntimeError):
    """Raised when an explicit integrity lifecycle cannot be proven safe."""


@dataclass
class IntegritySession:
    """Bind a sealed manifest and journal to an explicit evaluation lifecycle.

    register captures the expected manifest before execution. Callers may
    verify it at each evaluation boundary and finalize the journal exactly once
    before producing a report. The default local paths do not construct a
    session, preserving their existing behavior.
    """

    paths: tuple[str | Path, ...]
    expected_manifest: tuple[dict[str, str], ...]
    expected_commitment: str
    journal: Any
    root: str | Path | None = None
    archive: Any | None = None
    _evaluation_verified: bool = field(default=False, init=False, repr=False)
    _journal_expected: str | None = field(default=None, init=False, repr=False)
    _journal_finalized: bool = field(default=False, init=False, repr=False)
    _execution_journals: list[tuple[Path, str]] = field(default_factory=list, init=False, repr=False)

    @classmethod
    def register(
        cls,
        paths: Iterable[str | Path],
        *,
        journal: Any,
        root: str | Path | None = None,
        archive: Any | None = None,
    ) -> IntegritySession:
        normalized_paths = tuple(paths)
        manifest = build_manifest(normalized_paths, root=root)
        return cls(
            normalized_paths,
            manifest,
            manifest_commitment(manifest),
            journal,
            root,
            archive,
        )

    def verify_before_evaluation(self) -> bool:
        """Fail closed when the registered sealed files no longer match."""
        if self._journal_finalized:
            raise IntegrityError("integrity lifecycle is already finalized")
        if (getattr(self.journal, "append", None) is None
                or getattr(self.journal, "digest", None) is None):
            raise IntegrityError("journal integrity API is unavailable")
        try:
            valid = runtime_integrity_check(
                self.paths, self.expected_manifest, root=self.root
            )
            commitment_valid = (
                manifest_commitment(self.expected_manifest) == self.expected_commitment
            )
        except (OSError, TypeError, ValueError) as exc:
            raise IntegrityError("manifest integrity verification failed") from exc
        if not valid or not commitment_valid:
            raise IntegrityError("manifest integrity verification failed")
        self._evaluation_verified = True
        return True

    def record_execution(
        self, *, candidate_id: str, task_id: str, seed: int, journal_sha256: str,
        journal_ref: str | Path | None = None,
    ) -> None:
        """Record a redacted execution reference in the bound journal."""
        if self._journal_finalized:
            raise IntegrityError("cannot append after journal finalization")
        append = getattr(self.journal, "append", None)
        if append is None:
            raise IntegrityError("journal append is unavailable")
        try:
            append(
                "evaluation_journal",
                candidate_id=str(candidate_id),
                task_id=str(task_id),
                seed=int(seed),
                journal_sha256=str(journal_sha256),
                journal_ref=str(journal_ref) if journal_ref is not None else None,
            )
            if journal_ref is not None:
                path = Path(journal_ref)
                if not path.is_absolute() and self.root is not None:
                    path = Path(self.root) / path
                self._execution_journals.append((path, str(journal_sha256)))
        except (OSError, TypeError, ValueError) as exc:
            raise IntegrityError("journal event recording failed") from exc

    def finalize_journal(self) -> str:
        """Append one digest marker after evaluation and return its expected digest."""
        if not self._evaluation_verified:
            raise IntegrityError("evaluation integrity was not verified")
        if self._journal_finalized:
            raise IntegrityError("journal digest is already finalized")
        try:
            expected = _journal_digest(self.journal)
            record_journal_digest(self.journal)
        except (OSError, TypeError, ValueError) as exc:
            raise IntegrityError("journal digest recording failed") from exc
        self._journal_expected = expected
        self._journal_finalized = True
        return expected

    def verify_before_report(self) -> bool:
        """Fail closed unless the finalized journal still matches its digest."""
        if not self._journal_finalized or self._journal_expected is None:
            raise IntegrityError("journal digest is missing")
        try:
            files_valid = all(
                path.is_file()
                and hashlib.sha256(path.read_bytes()).hexdigest() == expected
                for path, expected in self._execution_journals
            )
            valid = files_valid and verify_journal_digest(
                self.journal, self._journal_expected, archive=self.archive
            )
        except Exception as exc:
            raise IntegrityError("journal integrity verification failed") from exc
        if not valid:
            raise IntegrityError("journal integrity verification failed")
        return True


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode(
        "utf-8"
    )


def _safe_path(path: str | Path, root: str | Path | None) -> Path:
    candidate = Path(path)
    if root is None:
        return candidate
    base = Path(root).resolve()
    resolved = candidate.resolve() if candidate.is_absolute() else (base / candidate).resolve()
    try:
        resolved.relative_to(base)
    except ValueError as exc:
        raise ValueError("path escapes integrity root") from exc
    return resolved


def build_manifest(
    paths: Iterable[str | Path], *, root: str | Path | None = None
) -> tuple[dict[str, str], ...]:
    """Return a sorted path/hash manifest without exposing file contents."""
    entries: list[dict[str, str]] = []
    for raw_path in paths:
        path = _safe_path(raw_path, root)
        if not path.is_file():
            raise ValueError(f"integrity path is not a file: {path}")
        display = path.relative_to(Path(root).resolve()).as_posix() if root else path.as_posix()
        entries.append(
            {"path": display, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
        )
    if not entries:
        raise ValueError("integrity manifest is empty")
    return tuple(sorted(entries, key=lambda entry: entry["path"]))


def manifest_commitment(manifest: Iterable[Mapping[str, str]]) -> str:
    """Hash a manifest in path order, independent of input iteration order."""
    entries = sorted(
        ({"path": str(item["path"]), "sha256": str(item["sha256"])} for item in manifest),
        key=lambda item: item["path"],
    )
    if not entries:
        raise ValueError("integrity manifest is empty")
    return hashlib.sha256(_canonical(entries)).hexdigest()


def verify_manifest(
    paths: Iterable[str | Path],
    expected: str,
    *,
    root: str | Path | None = None,
) -> bool:
    """Return false for a changed file or invalid commitment."""
    try:
        return manifest_commitment(build_manifest(paths, root=root)) == expected
    except (OSError, TypeError, ValueError):
        return False


def runtime_integrity_check(
    paths: Iterable[str | Path],
    expected_manifest: Iterable[Mapping[str, str]] | str,
    *,
    root: str | Path | None = None,
) -> bool:
    """Verify files against a manifest or its commitment."""
    try:
        actual = build_manifest(paths, root=root)
        if isinstance(expected_manifest, str):
            return manifest_commitment(actual) == expected_manifest
        expected = tuple(
            sorted(
                (
                    {"path": str(item["path"]), "sha256": str(item["sha256"])}
                    for item in expected_manifest
                ),
                key=lambda item: item["path"],
            )
        )
        return actual == expected
    except (OSError, TypeError, ValueError):
        return False


def record_journal_digest(journal: Any, *, label: str = "evaluation") -> str:
    """Record the current journal digest without adding journal contents."""
    digest = _journal_digest(journal)
    events = getattr(journal, "events", ())
    if any(event.get("kind") == "integrity_journal_digest" for event in events):
        raise IntegrityError("journal digest is already recorded")
    append = getattr(journal, "append", None)
    if append is None:
        raise TypeError("journal must provide append")
    append("integrity_journal_digest", label=label, digest=digest)
    return digest


def verify_journal_digest(journal: Any, expected: str, *, archive: Any | None = None) -> bool:
    """Verify a journal digest and optional archive journal references."""
    try:
        events = getattr(journal, "events", ())
        markers = [
            index
            for index, event in enumerate(events)
            if event.get("kind") == "integrity_journal_digest"
        ]
        if markers:
            marker = markers[-1]
            if marker != len(events) - 1:
                return False
            if events[marker].get("digest") != expected:
                return False
            journal = copy(journal)
            journal.events = list(events[:marker])
        if _journal_digest(journal) != expected:
            return False
        verifier = getattr(archive, "verify_journals", None)
        return verifier is None or bool(verifier())
    except (OSError, TypeError, ValueError):
        return False


def probe_candidate_context(
    context: Any,
    *,
    markers: Iterable[str] = (),
    sensitive_fields: Iterable[str] = _DEFAULT_SENSITIVE_FIELDS,
) -> bool:
    """Return true when proposer-visible context contains contamination signals."""
    encoded = _canonical(context).decode("utf-8").lower()
    fields = {str(field).lower() for field in sensitive_fields}
    return any(marker.lower() in encoded for marker in markers) or any(
        json.dumps(field).lower() in encoded for field in fields
    )


def contamination_categories(
    context: Any,
    *,
    markers: Iterable[str] = (),
    sensitive_fields: Iterable[str] = _DEFAULT_SENSITIVE_FIELDS,
) -> tuple[str, ...]:
    """Return fixed categories only, so diagnostics never disclose sensitive values."""
    categories: list[str] = []
    encoded = _canonical(context).decode("utf-8").lower()
    fields = {str(field).lower() for field in sensitive_fields}
    if any(marker.lower() in encoded for marker in markers):
        categories.append("sealed_marker")
    if any(json.dumps(field).lower() in encoded for field in fields):
        categories.append("sensitive_field")
    return tuple(categories)


def _journal_digest(journal: Any) -> str:
    digest = getattr(journal, "digest", None)
    if digest is None:
        raise TypeError("journal must provide digest")
    return str(digest())

