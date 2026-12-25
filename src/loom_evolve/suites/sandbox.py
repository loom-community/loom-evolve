"""Isolated execution for free-form code-repair patches.

The sandbox is deliberately Linux-specific: candidate code runs in fresh user,
mount, IPC, PID, and network namespaces with strict process resource limits.
"""
from __future__ import annotations

import json
import os
import resource
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class SandboxResult:
    passed: int
    total: int
    isolated: bool
    timed_out: bool = False
    error: str | None = None


def _limits() -> None:
    resource.setrlimit(resource.RLIMIT_CPU, (2, 2))
    resource.setrlimit(resource.RLIMIT_AS, (128 * 1024 * 1024, 128 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_FSIZE, (1024 * 1024, 1024 * 1024))
    # NPROC cannot be lowered safely before unshare forks (the host UID may
    # already own many processes); PID namespace + CPU timeout bound spawning.
    resource.setrlimit(resource.RLIMIT_NOFILE, (32, 32))


def _apply_unified_patch(root: Path, patch: str, source: str | None = None) -> bool:
    if source is None:
        source = (root / 'solution.py').read_text(encoding='utf-8')
    if len(patch.encode()) > 16_384 or "\x00" in patch:
        return False
    patch = _strip_fences(patch)
    if not patch.strip():
        return True  # empty patch = run original source unchanged
    if "@@" not in patch and "def " in patch:
        # Model returned a full corrected file instead of a diff.
        (root / "solution.py").write_text(patch, encoding="utf-8")
        return True
    for strip in (0, 1):
        # Fresh copy per attempt: a failed patch run may leave .rej/.orig
        # or partially applied hunks that poison the next attempt.
        (root / "solution.py").write_text(source, encoding="utf-8")
        for junk in root.glob("solution.py.*"):
            junk.unlink(missing_ok=True)
        try:
            result = subprocess.run(
                ["patch", "--batch", "--forward", "--fuzz=3", f"-p{strip}"], input=patch,
                cwd=root, text=True, capture_output=True, timeout=2, check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        if result.returncode == 0:
            return True
    return False


def _strip_fences(patch: str) -> str:
    lines = patch.strip().splitlines()
    if lines and lines[0].startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].startswith("```"):
        lines = lines[:-1]
    return "\n".join(lines) + "\n"


def run_patch(source: str, patch: str, hidden_cases: list[dict[str, Any]], *,
              timeout_s: float = 3.0, entry: str = "reconcile") -> SandboxResult:
    """Apply a candidate diff and run hidden cases without network access."""
    unshare = shutil.which("unshare")
    if unshare is None:
        return SandboxResult(0, len(hidden_cases), False, error="unshare_unavailable")
    with tempfile.TemporaryDirectory(prefix="loom-rsi-repair-") as directory:
        root = Path(directory)
        (root / "solution.py").write_text(source, encoding="utf-8")
        if not _apply_unified_patch(root, patch, source):
            return SandboxResult(0, len(hidden_cases), True, error="invalid_patch")
        runner = (
            "import importlib.util,json,sys\n"
            "spec=importlib.util.spec_from_file_location('solution','solution.py')\n"
            "m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n"
            "cases=json.load(open('cases.json',encoding='utf-8')); passed=0\n"
            "for c in cases:\n"
            " try:\n"
            f"  got=getattr(m,{entry!r})(*c['args']); ok=(got==c['expected'])\n"
            " except Exception as e: ok=(c.get('raises')==type(e).__name__)\n"
            " passed += int(ok)\n"
            "print(json.dumps({'passed':passed,'total':len(cases)}))\n"
        )
        (root / "runner.py").write_text(runner, encoding="utf-8")
        (root / "cases.json").write_text(json.dumps(hidden_cases), encoding="utf-8")
        command = [
            unshare, "--user", "--map-root-user", "--net", "--mount", "--ipc", "--pid", "--fork",
            sys_executable(), "-I", "-S", "runner.py",
        ]
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "PYTHONHASHSEED": "0"}
        try:
            completed = subprocess.run(
                command, cwd=root, env=env, text=True, capture_output=True,
                timeout=timeout_s, preexec_fn=_limits, check=False,
            )
        except subprocess.TimeoutExpired:
            return SandboxResult(0, len(hidden_cases), True, timed_out=True, error="timeout")
        if completed.returncode != 0:
            return SandboxResult(0, len(hidden_cases), True, error="execution_failed")
        try:
            payload = json.loads(completed.stdout.strip())
            return SandboxResult(int(payload["passed"]), int(payload["total"]), True)
        except (ValueError, KeyError, TypeError):
            return SandboxResult(0, len(hidden_cases), True, error="invalid_result")


def sys_executable() -> str:
    import sys
    return sys.executable
