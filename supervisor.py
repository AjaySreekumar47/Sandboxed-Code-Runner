"""Trusted lifecycle journal, deadlines and lock-protected recovery (Linux)."""
import contextlib
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import signal
import threading
import time
import uuid

class Expired(RuntimeError):
    pass

class Interrupted(RuntimeError):
    pass

class Budget:
    def __init__(self, seconds, clock=time.monotonic, cancel=None):
        self.clock, self.cancel = clock, cancel
        self.started = clock()
        self.end = self.started + seconds

    def remaining(self):
        if self.cancel and self.cancel['requested']:
            raise Interrupted('supervisor received termination signal')
        value = self.end - self.clock()
        if value <= 0:
            raise Expired('submission deadline exceeded')
        return value

def atomic(path, data):
    tmp = path.with_suffix('.tmp-' + uuid.uuid4().hex)
    try:
        with tmp.open('x') as f:
            os.chmod(tmp, 0o600)
            json.dump(data, f, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        tmp.unlink(missing_ok=True)

class Store:
    def __init__(self, budget=None):
        import runner
        budget = budget or Budget(5)
        self.root = runner.ROOT/'.runner-state'
        self.root.mkdir(mode=0o700, exist_ok=True)
        if self.root.is_symlink():
            raise ValueError('state root must not be a symlink')
        self.root.chmod(0o700)
        with (self.root/'registry.lock').open('a') as f:
            while True:
                budget.remaining()
                try:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    time.sleep(min(.01, budget.remaining()))
            owner = self.root/'owner.json'
            if not owner.exists():
                atomic(owner, {'runner_id': uuid.uuid4().hex})
            self.owner = json.loads(owner.read_text())['runner_id']
        self.history = self.root/'history'
        self.history.mkdir(mode=0o700, exist_ok=True)
        self.traces = self.root/'traces'
        self.traces.mkdir(mode=0o700, exist_ok=True)

    def path(self, job):
        if not re.fullmatch('[0-9a-f]{32}', job):
            raise ValueError('invalid job identity')
        return self.root/(job+'.json')

    def lock(self, job):
        self.path(job)
        f = (self.root/(job+'.lock')).open('a')
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            f.close()
            return None
        return f

    def event(self, job, operation, **fields):
        try:
            with (self.traces/(job+'.jsonl')).open('a') as stream:
                stream.write(json.dumps(dict(monotonic=time.monotonic(), operation=operation, **fields))+'\n')
        except OSError:
            pass

    def write(self, record):
        self.event(record['job_id'], 'journal_write_begin', phase=record['phase'])
        atomic(self.path(record['job_id']), record)
        self.event(record['job_id'], 'journal_write_end', phase=record['phase'])

    def archive(self, record):
        self.write(record)
        self.event(record['job_id'], 'archive_begin')
        # Keep the retryable record until the history copy is durably committed.
        atomic(self.history/(record['job_id']+'.json'), record)
        self.path(record['job_id']).unlink()
        for folder in (self.root, self.history):
            fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        self.event(record['job_id'], 'archive_end')

def validate_record(store, record):
    import runner
    job = record['job_id']
    store.path(job)
    if record['runner_id'] != store.owner or record['label'] != runner.LABEL+'='+job or record['schema'] != 1:
        raise ValueError('record is not owned by this runner')
    stage = Path(record['staging_path'])
    if stage.is_symlink() or stage.parent != runner.ROOT/'.runner-staging' or not stage.name.startswith('sandbox-'+job+'-'):
        raise ValueError('record staging path is not owned by this job')
    if stage.parent.is_symlink() or stage.resolve().parent != (runner.ROOT/'.runner-staging').resolve():
        raise ValueError('staging parent is not trusted')
    return stage

def finalize(backend, store, record, grace=5):
    """Verify backend, exact label/name/config, remove, verify absence, archive."""
    import runner
    budget = Budget(grace)
    evidence = {'label': record['label'], 'zero_containers': False, 'staging_absent': False}
    errors = []
    try:
        stage = validate_record(store, record)
        store.event(record['job_id'], 'cleanup_identity_begin')
        identity = backend.identity(timeout=budget.remaining())
        store.event(record['job_id'], 'cleanup_identity_end')
        if identity != record['backend']:
            raise ValueError('recorded Docker backend does not match current backend')
        ids = backend.call('ps', '-aq', '--no-trunc', '--filter', 'label='+record['label'], timeout=budget.remaining()).split()
        verified = []
        for cid in ids:
            if not re.fullmatch('[0-9a-f]{64}', cid):
                raise ValueError('invalid backend container identity')
            c = backend.inspect(cid, timeout=budget.remaining())
            if c.get('Id') != cid or c.get('Name') != '/sandbox-'+record['job_id']:
                raise ValueError('container name/ID is not the recorded job')
            if record.get('container_id') and record['container_id'] != cid:
                raise ValueError('container ID does not match durable record')
            conf = c['Config']
            mounts = [m for m in c['Mounts'] if m.get('Type') != 'tmpfs']
            expected_sources = {(str(stage/name), '/job/'+name) for name in ('count_categories.py', 'orders.csv')}
            actual_sources = {(m['Source'], m['Destination']) for m in mounts if m.get('Type') == 'bind'}
            if conf.get('Image') != record['image'] or conf.get('Labels', {}).get(runner.LABEL) != record['job_id'] or actual_sources != expected_sources or len(mounts) != 2:
                raise ValueError('container does not match recorded image/label/staged sources')
            verified.append(cid)
        if record.get('container_id') and record['container_id'] not in ids:
            # Exact label lookup plus a global ID listing verifies the known ID
            # did not survive with altered labels. Never remove such a container.
            all_ids = backend.call('ps', '-aq', '--no-trunc', timeout=budget.remaining()).split()
            if record['container_id'] in all_ids:
                raise ValueError('recorded container exists without the exact job label')
        if record.get('create_uncertain') and not verified:
            raise ValueError('create outcome remains uncertain; retry reconciliation when exact container is observable')
        if verified:
            record['container_id'] = verified[0]
            record['create_uncertain'] = False
            store.write(record)
        for cid in verified:
            store.event(record['job_id'], 'container_remove_begin', container_id=cid)
            backend.call('rm', '-f', cid, timeout=budget.remaining())
            store.event(record['job_id'], 'container_remove_end', container_id=cid)
        if backend.call('ps', '-aq', '--no-trunc', '--filter', 'label='+record['label'], timeout=budget.remaining()):
            raise ValueError('job containers remain')
        evidence['zero_containers'] = True
        budget.remaining()
        if stage.exists():
            for p in stage.iterdir():
                if p.name not in ('count_categories.py', 'orders.csv') or p.is_symlink() or not p.is_file():
                    raise ValueError('unexpected staged entry; refusing recursive cleanup')
                p.chmod(0o600)
            store.event(record['job_id'], 'staging_remove_begin')
            shutil.rmtree(stage)
            store.event(record['job_id'], 'staging_remove_end')
        evidence['staging_absent'] = not stage.exists()
        if not evidence['staging_absent']:
            raise ValueError('staging remains')
        budget.remaining()
        evidence['removal_verified_monotonic'] = time.monotonic()
    except Exception as e:
        errors.append(str(e))
        store.event(record['job_id'], 'cleanup_error', diagnostic=str(e))
    from docker_transport import still_running
    requests = record.get('termination_requests',[]) + getattr(backend,'pending_terminations',[])
    pending = list({(item['pid'], item['start_ticks']):item for item in requests if still_running(item)}.values())
    record['termination_requests'] = pending
    if pending:
        errors.append('Docker CLI/reaper termination remains unverified: '+str(pending))
    record.update(cleanup_ok=not errors, cleanup_errors=errors, cleanup_evidence=evidence)
    record['phase'] = 'finalized' if not errors else 'unresolved'
    if errors:
        store.write(record)
    else:
        store.archive(record)
    return not errors, errors, evidence

def lifecycle(backend, image, script, csv, job=None, seconds=30, grace=5, clock=time.monotonic):
    import runner
    job = job or uuid.uuid4().hex
    cancel = {'requested': False, 'handled_at': None}
    budget = Budget(seconds, clock, cancel)
    result = dict(job_id=job, status='launch_error', exit_code=None, stdout='', stderr='',
                  elapsed_ms=0, cleanup_ok=False, truncated=[False, False], submission_started_monotonic=budget.started,
                  submission_budget_seconds=seconds, cleanup_grace_seconds=grace)
    store, record, lock = None, None, None
    previous = {}
    def on_signal(number, frame):
        cancel.update(requested=True, handled_at=clock())
    if threading.current_thread() is threading.main_thread():
        for sig in (signal.SIGTERM, signal.SIGINT):
            previous[sig] = signal.signal(sig, on_signal)
    try:
        store = Store(budget)
        lock = store.lock(job)
        if lock is None:
            raise ValueError('job already owned')
        backend_identity = backend.identity(timeout=budget.remaining())
        staging_root = runner.ROOT/'.runner-staging'
        staging_root.mkdir(mode=0o700, exist_ok=True)
        if staging_root.is_symlink():
            raise ValueError('staging root must not be a symlink')
        staging_root.chmod(0o700)
        stage = Path(tempfile_mkdtemp('sandbox-'+job+'-', staging_root))
        result['staging_path'] = str(stage)
        # Journal the staging identity before writing inputs or requesting create.
        record = {'schema': 1, 'runner_id': store.owner, 'job_id': job,
                  'label': runner.LABEL+'='+job, 'staging_path': str(stage), 'image': image,
                  'backend': backend_identity, 'container_id': None,
                  'create_uncertain': False, 'phase': 'staged', 'submission_started_monotonic': budget.started,
                  'submission_deadline_monotonic': budget.end, 'owner_pid': os.getpid()}
        store.write(record)
        result.update(record_path=str(store.path(job)), backend=record['backend'], job_label=record['label'])
        for name, data in [('count_categories.py', script), ('orders.csv', csv)]:
            target = stage/name
            target.write_bytes(data)
            target.chmod(0o444)
        stage.chmod(0o755)
        budget.remaining()
        record.update(phase='creating', create_uncertain=True)
        store.write(record)
        cid = backend.call(*runner.policy(image, job, stage), timeout=budget.remaining())
        if not re.fullmatch('[0-9a-f]{64}', cid):
            raise ValueError('invalid created container ID')
        record.update(container_id=cid, create_uncertain=False, phase='created')
        store.write(record)
        result['container_id'] = cid
        budget.remaining()
        config = backend.inspect(cid, timeout=budget.remaining())
        runner.verify_config(config, image, job, stage)
        result['inspection'] = {k: config[k] for k in ('HostConfig', 'Config', 'Mounts')}
        result['policy_verified'] = True
        record['phase'] = 'starting'
        store.write(record)
        budget.remaining()
        store.event(job, 'execute_begin', container_id=cid)
        code, out, err, truncated, state = backend.execute(cid, budget=budget)
        store.event(job, 'execute_end', exit_code=code)
        observations = getattr(backend, 'execution_observations', {})
        if observations.get('container_id') == cid:
            result['observed_timings'] = observations.copy()
        result.update(status='completed' if code == 0 else 'process_error', exit_code=code,
                      stdout=out, stderr=err, truncated=truncated, container_state=state)
    except (Expired, Interrupted, runner.ExecutionStopped) as e:
        status = 'interrupted' if cancel['requested'] or isinstance(e, Interrupted) else 'timeout'
        result.update(status=status, diagnostic=str(e))
        if isinstance(e, runner.ExecutionStopped):
            result.update(stdout=e.stdout, stderr=e.stderr, truncated=e.truncated)
    except Exception as e:
        # Any failed create RPC can leave an asynchronous daemon outcome.
        # Only a returned, valid ID or exact-container reconciliation resolves it.
        result['diagnostic'] = str(e)
        if cancel['requested']:
            result['status'] = 'interrupted'
        elif isinstance(e, runner.BackendTimeout) or clock() >= budget.end:
            result['status'] = 'timeout'
    finally:
        result['workload_status'] = result['status']
        result['signal_handled_monotonic'] = cancel['handled_at']
        result['cleanup_started_monotonic'] = clock()
        if record:
            record['outcome'] = result.copy()
            try:
                store.write(record)
                ok, errors, evidence = finalize(backend, store, record, grace)
                result.update(cleanup_ok=ok, cleanup_errors=errors, cleanup_evidence=evidence,
                              cleanup_status='verified' if ok else 'unverified')
                result['record_retained'] = not ok
            except Exception as e:
                result.update(cleanup_ok=False, cleanup_status='unverified', cleanup_errors=[str(e)], record_retained=True)
        else:
            result.update(cleanup_ok=False, cleanup_status='unverified', cleanup_errors=['durable identity not established'])
        result['elapsed_ms'] = max(0, int((clock()-budget.started)*1000))
        result['submission_finished_monotonic'] = clock()
        if lock:
            lock.close()
        for sig, handler in previous.items():
            signal.signal(sig, handler)
    return result

def tempfile_mkdtemp(prefix, folder):
    import tempfile
    return tempfile.mkdtemp(prefix=prefix, dir=folder)

def recover(backend, grace=5):
    store = Store()
    reports = []
    for path in sorted(store.root.glob('*.json')):
        if not re.fullmatch('[0-9a-f]{32}', path.stem):
            continue
        lock = store.lock(path.stem)
        if lock is None:
            reports.append({'job_id': path.stem, 'status': 'skipped_active'})
            continue
        with lock:
            try:
                record = json.loads(path.read_text())
                if record['job_id'] != path.stem:
                    raise ValueError('record filename/job mismatch')
                ok, errors, evidence = finalize(backend, store, record, grace)
                reports.append({'job_id': path.stem, 'container_id': record.get('container_id'),
                    'status': 'recovered' if ok else 'unresolved', 'cleanup_ok': ok,
                    'cleanup_errors': errors, 'cleanup_evidence': evidence,
                    'staging_path': record['staging_path'], 'prior_outcome': record.get('outcome'),
                    'record_retained': not ok})
            except Exception as e:
                reports.append({'job_id': path.stem, 'status': 'unresolved', 'cleanup_ok': False, 'diagnostic': str(e), 'record_retained': True})
    return {'status': 'completed' if all(r['status']!='unresolved' for r in reports) else 'recovery_error', 'jobs': reports}
