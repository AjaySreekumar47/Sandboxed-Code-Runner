"""Phase 1 fixed-policy Docker runner. No submission executes on the host."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import uuid

ROOT = Path(__file__).resolve().parent
LABEL = 'sandbox.job'
CAP = 65536
READY_MARKER = b'BENCH_READY_V1\n'

class BackendError(RuntimeError):
    pass

class ProbeError(BackendError):
    def __init__(self, report):
        super().__init__('trusted probe failed: ' + json.dumps(report))
        self.report = report

class BackendTimeout(BackendError):
    pass

class ExecutionStopped(BackendError):
    def __init__(self, message, stdout, stderr, truncated):
        super().__init__(message)
        self.stdout, self.stderr, self.truncated = stdout, stderr, truncated

class Docker:
    def call(self, *args, timeout=10):
        from docker_transport import capture, TransportFailure
        try:
            code, out, err, truncated = capture(['docker', *args], timeout)
        except TransportFailure as e:
            self.pending_terminations = getattr(self,'pending_terminations',[]) + e.pending_terminations
            error = BackendTimeout if isinstance(e.cause, TimeoutError) else BackendError
            raise error(f'docker {args[0]}: {e}') from e
        except OSError as e:
            raise BackendError(f'docker {args[0]}: {e}') from e
        if any(truncated):
            raise BackendError(f'docker {args[0]}: response exceeded capture limit')
        if code:
            raise BackendError(f'docker {args[0]}: {err.strip()}')
        return out.strip()

    def inventory(self):
        report = {'overrides': {k: os.environ.get(k) for k in ('DOCKER_HOST', 'DOCKER_CONTEXT')}}
        report['context'] = self.call('context', 'show')
        report['context_inspect'] = json.loads(self.call('context', 'inspect'))
        report['version'] = json.loads(self.call('version', '--format', '{{json .}}'))
        report['info'] = json.loads(self.call('info', '--format', '{{json .}}'))
        info = report['info']
        if info.get('OSType') != 'linux':
            raise BackendError('Linux Docker server required')
        if info.get('CgroupVersion') != '2':
            raise BackendError('Phase 1 requires observable cgroup v2')
        if any('rootless' in s for s in info.get('SecurityOptions', [])) and info.get('CgroupDriver') != 'systemd':
            raise BackendError('rootless Docker requires systemd cgroup driver')
        if not any('seccomp' in s and 'builtin' in s for s in info.get('SecurityOptions', [])):
            raise BackendError('Docker builtin default seccomp evidence required')
        if sys.platform != 'linux':
            raise BackendError('Run from Ubuntu WSL 2 or a conventional Linux VM; Windows staging is unsupported')
        if str(ROOT).startswith('/mnt/'):
            raise BackendError('Keep checkout and staging on the Ubuntu filesystem')
        return report

    def identity(self, timeout=10):
        end = time.monotonic() + timeout
        def call(*args):
            from supervisor import Expired
            left = end-time.monotonic()
            if left <= 0:
                raise Expired('backend identity deadline exceeded')
            return self.call(*args, timeout=left)
        context = call('context', 'show')
        inspected = json.loads(call('context', 'inspect'))[0]
        engine_id = call('info', '--format', '{{.ID}}')
        return {'context': context, 'endpoint': inspected['Endpoints']['docker']['Host'],
                'engine_id': engine_id, 'overrides': {k: os.environ.get(k) for k in ('DOCKER_HOST', 'DOCKER_CONTEXT')}}

    def inspect(self, cid, timeout=10):
        return json.loads(self.call('inspect', cid, timeout=timeout))[0]

    def execute(self, cid, budget=None):
        from supervisor import Budget, Expired, Interrupted
        from docker_transport import capture, TransportFailure
        budget = budget or Budget(30)
        observations = {'container_id': cid, 'readiness_observed_monotonic': None, 'workload_exit_observed_monotonic': None}
        self.execution_observations = observations
        def observe(i, prefix, observed_at):
            if i == 1 and observations['readiness_observed_monotonic'] is None and prefix.startswith(READY_MARKER):
                observations['readiness_observed_monotonic'] = observed_at
        try:
            _, out, err, truncated = capture(['docker', 'start', '--attach', cid],
                budget.remaining(), caps=(CAP,CAP), remaining=budget.remaining, on_chunk=observe)
        except TransportFailure as e:
            self.pending_terminations = getattr(self,'pending_terminations',[]) + e.pending_terminations
            if isinstance(e.cause, (TimeoutError, Expired, Interrupted)):
                raise ExecutionStopped(str(e), e.stdout, e.stderr, e.truncated) from e
            raise BackendError(str(e)) from e
        except OSError as e:
            raise BackendError(str(e)) from e
        state = self.inspect(cid, timeout=budget.remaining())['State']
        if not state.get('StartedAt') or state['StartedAt'].startswith('0001-'):
            raise BackendError('container did not start: '+err)
        if state.get('Running') or state.get('Error'):
            raise BackendError('container did not finish cleanly: '+str(state))
        observations['workload_exit_observed_monotonic'] = time.monotonic()
        return state['ExitCode'], out, err, truncated, state


def policy(image, job, stage):
    return ['create', '--pull=never', '--name', 'sandbox-' + job, '--label', LABEL + '=' + job,
            '--network=none', '--cgroupns=private', '--read-only',
            '--user=65534:65534', '--cap-drop=ALL', '--security-opt=no-new-privileges:true',
            '--init', '--log-driver=none', '--cpus=0.5', '--memory=134217728',
            '--memory-swap=134217728', '--pids-limit=64',
            '--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=16777216,mode=1777',
            '--mount', f'type=bind,src={stage / "count_categories.py"},dst=/job/count_categories.py,readonly',
            '--mount', f'type=bind,src={stage / "orders.csv"},dst=/job/orders.csv,readonly',
            '--workdir=/job', '--env=PYTHONDONTWRITEBYTECODE=1', '--env=PYTHONUNBUFFERED=1',
            '--entrypoint=python3', image, '-I', '-B', '/job/count_categories.py']


def verify_config(c, image, job, stage):
    h, conf = c['HostConfig'], c['Config']
    expected = {'NetworkMode': 'none', 'PidMode': '', 'CgroupnsMode': 'private',
                'ReadonlyRootfs': True, 'Init': True, 'NanoCpus': 500000000,
                'Memory': 134217728, 'MemorySwap': 134217728, 'PidsLimit': 64}
    for k, v in expected.items():
        if h.get(k) != v:
            raise BackendError(f'policy mismatch {k}: {h.get(k)!r}')
    if h.get('CapDrop') != ['ALL'] or h.get('CapAdd') or h.get('Privileged'):
        raise BackendError('capability/privilege mismatch')
    if set(h.get('SecurityOpt') or []) != {'no-new-privileges:true'}:
        raise BackendError('security options mismatch (default seccomp required)')
    if h.get('LogConfig', {}).get('Type') != 'none' or h.get('Tmpfs') != {'/tmp': 'rw,noexec,nosuid,nodev,size=16777216,mode=1777'}:
        raise BackendError('scratch/log policy mismatch')
    if conf.get('User') != '65534:65534' or conf.get('Tty') or conf.get('Image') != image:
        raise BackendError('identity/image/TTY mismatch')
    if conf.get('Entrypoint') != ['python3'] or conf.get('Cmd') != ['-I', '-B', '/job/count_categories.py']:
        raise BackendError('command mismatch')
    if conf.get('Labels', {}).get(LABEL) != job:
        raise BackendError('job label mismatch')
    mounts = [m for m in c.get('Mounts', []) if m.get('Type') != 'tmpfs']
    actual = {(m['Source'], m['Destination'], m['RW'], m['Type']) for m in mounts}
    expected_mounts = {(str(stage / name), '/job/' + name, False, 'bind') for name in ('count_categories.py', 'orders.csv')}
    if actual != expected_mounts or len(mounts) != 2:
        raise BackendError('input mounts mismatch')


def read_regular(path):
    # Open once, reject links and nonregular objects before copying approved bytes.
    p = Path(path)
    if p.is_symlink():
        raise ValueError(f'input must not be a symlink: {p}')
    fd = os.open(p, os.O_RDONLY | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_NOFOLLOW', 0))
    with os.fdopen(fd, 'rb') as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise ValueError(f'input must be a regular file: {p}')
        return f.read()


def lifecycle(backend, image, script, csv, job=None, seconds=30, grace=5, clock=time.monotonic):
    from supervisor import lifecycle as supervise
    return supervise(backend, image, script, csv, job, seconds, grace, clock)


def preflight(backend):
    report = backend.inventory()
    image = (ROOT / 'image.lock').read_text().strip()
    if not re.fullmatch(r'python@sha256:[0-9a-f]{64}', image):
        raise BackendError('image.lock must contain python@sha256:<64 hex digits>')
    local = json.loads(backend.call('image', 'inspect', image))[0]
    if image not in local.get('RepoDigests', []) or local.get('Os') != 'linux':
        raise BackendError('pinned Linux Python image is not locally available')
    report.update(image=image, image_id=local['Id'])
    probe = lifecycle(backend, image, (ROOT / 'probe.py').read_bytes(), b'runner-probe-marker\n')
    report['probe'] = probe
    lines = probe['stdout'].splitlines()
    if (probe['status'] != 'completed' or not probe['cleanup_ok'] or probe['stderr'] or
            len(lines) != 2 or lines[1] != 'PREFLIGHT_OK'):
        raise ProbeError(report)
    report['effective'] = json.loads(lines[0])
    return image, report


def submit(backend, script, csv, seconds=30):
    job = uuid.uuid4().hex
    start = time.monotonic()
    try:
        script_data, csv_data = read_regular(script), read_regular(csv)
    except (OSError, ValueError) as e:
        return dict(job_id=job, status='validation_error', exit_code=None, stdout='', stderr='',
                    elapsed_ms=0, cleanup_ok=True, diagnostic=str(e))
    preflight_started = time.monotonic()
    try:
        image, report = preflight(backend)
    except (BackendError, OSError, ValueError, KeyError) as e:
        return dict(job_id=job, status='preflight_error', exit_code=None, stdout='', stderr='',
                    elapsed_ms=int((time.monotonic()-start)*1000), cleanup_ok=getattr(e, 'report', {}).get('probe', {}).get('cleanup_ok', True), diagnostic=str(e),
                    preflight=getattr(e, 'report', None))
    preflight_finished = time.monotonic()
    result = lifecycle(backend, image, script_data, csv_data, job, seconds=seconds)
    result.update(preflight_started_monotonic=preflight_started, preflight_finished_monotonic=preflight_finished)
    result['preflight'] = report
    result['input_sha256'] = [hashlib.sha256(d).hexdigest() for d in (script_data, csv_data)]
    return result


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('preflight')
    sub.add_parser('recover')
    run = sub.add_parser('run')
    run.add_argument('--script', required=True)
    run.add_argument('--csv', required=True)
    run.add_argument('--budget-seconds', type=float, default=30, help='trusted operator submission deadline (0 < seconds <= 30)')
    args = parser.parse_args()
    backend = Docker()
    if args.command == 'run':
        if not 0 < args.budget_seconds <= 30:
            parser.error('budget must be between zero and 30 seconds')
        result = submit(backend, args.script, args.csv, seconds=args.budget_seconds)
    elif args.command == 'recover':
        from supervisor import recover
        result = recover(backend)
        print(json.dumps(result, sort_keys=True))
        return 0 if result['status'] == 'completed' else 1
    else:
        try:
            _, report = preflight(backend)
            result = dict(status='completed', cleanup_ok=True, preflight=report)
        except (BackendError, OSError, ValueError, KeyError) as e:
            result = dict(status='preflight_error', exit_code=None, diagnostic=str(e), cleanup_ok=False)
    if result.get('diagnostic'):
        print(result['diagnostic'], file=sys.stderr)
    if result.get('cleanup_errors'):
        print('; '.join(result['cleanup_errors']), file=sys.stderr)
    print(json.dumps(result, sort_keys=True))
    return 0 if result['status'] == 'completed' and result['cleanup_ok'] else 1

if __name__ == '__main__':
    sys.modules['runner'] = sys.modules[__name__]
    sys.exit(main())
