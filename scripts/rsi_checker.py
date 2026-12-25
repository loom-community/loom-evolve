"""Build with `python scripts/rsi_checker.py`, then run one Linux container per repair."""
from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
from functools import cache
from pathlib import Path
from typing import Any

from loom_evolve.suites.protocols import TaskResult
from loom_evolve.suites.tasks import BuiltinTask

_ROOT = Path(__file__).resolve().parents[1]
_SUITES = _ROOT / 'src/loom_evolve/suites'
_ENTRYPOINT = b'''import json, sys
sys.path.insert(0, '/app/src')
from loom_evolve.suites.tasks import BuiltinTask

request = json.load(sys.stdin)
result = BuiltinTask(**request['task']).check(request['output'])
print(json.dumps(vars(result)))
'''


@cache
def _ensure_image() -> str:
    # Only these files can enter the temporary Docker build context. Namespace
    # packages avoid loading the main application and its model integrations.
    files = {
        'Dockerfile': Path(__file__).with_suffix('.Dockerfile').read_bytes(),
        'entrypoint.py': _ENTRYPOINT,
        # protocols.py imports WorkflowSpec solely for a deferred type hint.
        'src/loom/workflow.py': b'from typing import Any as WorkflowSpec\n',
    }
    for name in ('protocols.py', 'tasks.py', 'sandbox.py'):
        files[f'src/loom_evolve/suites/{name}'] = (_SUITES / name).read_bytes()
    digest = hashlib.sha256()
    for name, data in files.items():
        digest.update(name.encode() + hashlib.sha256(data).digest())
    tag = 'loom-rsi-checker:' + digest.hexdigest()[:24]
    probe = subprocess.run(['docker', 'image', 'inspect', tag], check=False, capture_output=True, timeout=15)
    if probe.returncode:
        with tempfile.TemporaryDirectory(prefix='loom-rsi-docker-') as directory:
            for name, data in files.items():
                target = Path(directory) / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            subprocess.run(['docker', 'build', '-t', tag, directory], check=True, timeout=240)
    return tag


def check_repair(task: BuiltinTask, seed: int, output: Any) -> TaskResult:
    """Return the original R1 result. Infrastructure failures stop the caller."""
    if task.category != 'code_repair' or task.split not in ('dev', 'validation'):
        raise ValueError('only public repair tasks are supported')
    if type(seed) is not int:
        raise TypeError('seed must be an integer')
    request = json.dumps({'task': {key: getattr(task, key) for key in
                                   ('id', 'split', 'category', 'difficulty')},
                          'seed': seed, 'output': output})
    command = ['docker', 'run', '--rm', '-i', '--pull=never', '--network=none', '--read-only',
               '--tmpfs', '/tmp:rw,nosuid,nodev,noexec,size=16m,mode=1777', '--cap-drop=ALL',
               '--security-opt', 'seccomp=unconfined', '--security-opt', 'no-new-privileges',
               '--user', '65532:65532', '--pids-limit', '64', '--memory', '256m', '--cpus', '1',
               _ensure_image()]
    completed = subprocess.run(command, input=request, text=True, capture_output=True,
                               timeout=15, check=True)
    result = json.loads(completed.stdout)
    return TaskResult(result['success'], result['score'], tuple(result['error_categories']))


if __name__ == '__main__':
    print(_ensure_image())
