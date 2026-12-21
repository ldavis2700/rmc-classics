"""Evidence that every required isolated browser process exited successfully.

This is CI execution evidence, never production or signed-device acceptance.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

STAGES = (
    ('verify-computer-spades-browser.cjs', 150),
    ('verify-computer-dominoes-browser.cjs', 120),
    ('verify-scrabble-browser.cjs', 120),
    ('verify-ludo-browser.cjs', 180),
    ('verify-snakes-browser.cjs', 120),
    ('verify-jenga-browser.cjs', 180),
    ('verify-crazy8-browser.cjs', 120),
    ('verify-table-browser.cjs', 600),
)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def identity(root, env):
    return dict(candidate_commit=env.get('RMC_CAPTURE_CANDIDATE', 'local'),
                run_id=env.get('GITHUB_RUN_ID', 'local'),
                run_attempt=env.get('GITHUB_RUN_ATTEMPT', 'local'),
                web_manifest_sha256=digest(root / 'frontend/build/rmc-release.json'))


def expected_stages(root):
    return [dict(script=name, timeout_seconds=timeout,
                 source_sha256=digest(root / 'scripts' / name), exit_code=0)
            for name, timeout in STAGES]


def validate(data, root, env):
    expected = dict(schema=1, scope='isolated-ci-browser-processes',
                    signed_device_validation=False, production_deployment_verified=False,
                    **identity(root, env), stages=expected_stages(root))
    if data != expected:
        raise ValueError('Browser acceptance incomplete, duplicated, stale, failed or mismatched')


def write_atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(data, indent=2) + '\n')
    temporary.replace(path)


class Acceptance:
    def __init__(self, root, env):
        self.root, self.env = Path(root), env
        if env.get('GITHUB_ACTIONS') == 'true':
            for key in ('RMC_BROWSER_ACCEPTANCE', 'RMC_CAPTURE_CANDIDATE',
                        'GITHUB_RUN_ID', 'GITHUB_RUN_ATTEMPT'):
                if not env.get(key):
                    raise ValueError('Missing CI browser acceptance setting: ' + key)
        self.path = Path(env['RMC_BROWSER_ACCEPTANCE']) if env.get('RMC_BROWSER_ACCEPTANCE') else None
        if self.path:
            self.path.unlink(missing_ok=True)  # A failed attempt cannot reuse an old receipt.
        self.stages = []
        self.failed = False
        self.started_identity = identity(self.root, env)
        self.expected = expected_stages(self.root)
        self.progress_path = self.path.with_suffix('.progress.json') if self.path else None
        self.progress_stages = [dict(script=s['script'], timeout_seconds=s['timeout_seconds'],
                                     source_sha256=s['source_sha256'], status='pending')
                                for s in self.expected]
        self.progress('initialized')

    def progress(self, status):
        # A hard termination may leave "running": its outcome is unknown, not passed.
        # Never record subprocess output, exception text, credentials or user records.
        if self.progress_path:
            write_atomic(self.progress_path, dict(
                schema=1, scope='isolated-ci-browser-progress-diagnostics',
                diagnostic_only=True, signed_device_validation=False,
                production_deployment_verified=False, **self.started_identity,
                status=status, stages=self.progress_stages))

    def run(self, name, timeout):
        index = len(self.stages)
        if self.failed or index >= len(STAGES) or (name, timeout) != STAGES[index]:
            self.failed = True
            self.progress('rejected')
            raise ValueError('Missing, duplicate, reordered or unexpected browser stage')
        started = time.monotonic()
        stage = self.progress_stages[index]
        stage['status'] = 'running'
        self.progress('running')
        print(f'START: {name}; timeout={timeout}s', flush=True)
        try:
            subprocess.run(['node', 'scripts/' + name], cwd=self.root,
                           env=self.env, check=True, timeout=timeout)
        except BaseException as error:
            self.failed = True
            stage['status'] = ('timeout' if isinstance(error, subprocess.TimeoutExpired)
                               else 'failed' if isinstance(error, Exception) else 'interrupted')
            stage['elapsed_seconds'] = round(time.monotonic() - started, 3)
            self.progress(stage['status'])
            raise
        print(f'PASS: {name}; elapsed={time.monotonic() - started:.1f}s', flush=True)
        self.stages.append(self.expected[index])
        stage.update(status='passed', elapsed_seconds=round(time.monotonic() - started, 3))
        self.progress('in_progress')

    def finish(self):
        if self.failed:
            raise ValueError('Failed browser execution cannot produce acceptance')
        data = dict(schema=1, scope='isolated-ci-browser-processes',
                    signed_device_validation=False, production_deployment_verified=False,
                    **self.started_identity, stages=self.stages)
        try:
            validate(data, self.root, self.env)
        except ValueError:
            self.failed = True
            self.progress('rejected')
            raise
        if self.path:
            write_atomic(self.path, data)
        self.progress('completed')
        print('PASS: all eight required browser stages completed; acceptance receipt validated', flush=True)
        return data


if __name__ == '__main__':
    root = Path(__file__).resolve().parents[1]
    for key in ('RMC_CAPTURE_CANDIDATE', 'GITHUB_RUN_ID', 'GITHUB_RUN_ATTEMPT', 'RMC_BROWSER_ACCEPTANCE'):
        if not os.environ.get(key):
            raise SystemExit('Missing acceptance identity: ' + key)
    validate(json.loads(Path(os.environ['RMC_BROWSER_ACCEPTANCE']).read_text()), root, os.environ)
    print('PASS: browser acceptance matches candidate, attempt, scripts and web manifest')

