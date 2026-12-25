import shutil
import subprocess

import pytest


def _unshare_works() -> bool:
    unshare = shutil.which("unshare")
    if unshare is None:
        return False
    try:
        return subprocess.run(
            [unshare, "--user", "--map-root-user", "--net", "true"],
            capture_output=True, timeout=10, check=False,
        ).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


_SANDBOX_TESTS = ("sandbox", "hidden_tests_partial", "evaluate_repair")


def pytest_collection_modifyitems(items):
    if _unshare_works():
        return
    skip = pytest.mark.skip(reason="unprivileged user namespaces unavailable on this host")
    for item in items:
        if any(name in item.name for name in _SANDBOX_TESTS):
            item.add_marker(skip)
