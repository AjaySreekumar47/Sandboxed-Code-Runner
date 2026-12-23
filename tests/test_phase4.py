"""Controlled backend/clock evidence for deadline and retryable recovery failures."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import runner
import supervisor
from test_runner import RecordingBackend, IMAGE, CID

def fault_cases():
    evidence = {'test_double': True}
    with tempfile.TemporaryDirectory() as directory, patch.object(runner, 'ROOT', Path(directory)):
        class Clock:
            now = 100.0
            def __call__(self):
                return self.now
        class Delayed(RecordingBackend):
            uncertain = False
            def call(self, *args, timeout=10):
                if args[0] == 'create':
                    store = supervisor.Store()
                    records = list(store.root.glob('[0-9a-f]'*32+'.json'))
                    assert len(records) == 1
                    record = json.loads(records[0].read_text())
                    assert record['phase'] == 'creating' and record['create_uncertain']
                    assert clock.now == record['submission_started_monotonic']
                    self.record_before_create = record
                    value = super().call(*args, timeout=timeout)
                    clock.now += 6
                    if self.uncertain:
                        self.exists = False
                        raise runner.BackendTimeout('controlled create stall')
                    return value
                return super().call(*args, timeout=timeout)
        clock = Clock()
        b = Delayed()
        r = runner.lifecycle(b, IMAGE, b'pass', b'x', seconds=5, clock=clock)
        assert r['status'] == 'timeout' and r['cleanup_ok']
        assert not any(c[0]=='execute' for c in b.calls)
        evidence['delayed_known_create'] = {'result':r, 'calls':b.calls, 'record_before_create':b.record_before_create}
        clock = Clock()
        b = Delayed(); b.uncertain = True
        r = runner.lifecycle(b, IMAGE, b'pass', b'x', seconds=5, clock=clock)
        assert r['status']=='timeout' and not r['cleanup_ok'] and Path(r['record_path']).exists()
        first = supervisor.recover(b)
        assert first['jobs'][0]['status']=='unresolved'
        b.exists = True
        retry = supervisor.recover(b)
        assert retry['jobs'][0]['status']=='recovered' and not Path(r['record_path']).exists()
        assert not any(c[0]=='execute' for c in b.calls)
        evidence['uncertain_create'] = {'result':r, 'first_recovery':first, 'retry':retry, 'calls':b.calls}
        b = RecordingBackend(start_failure=True)
        r = runner.lifecycle(b, IMAGE, b'pass', b'x')
        assert r['status']=='launch_error' and r['cleanup_ok'] and ('rm','-f',CID) in b.calls
        evidence['startup_failure'] = {'result':r, 'calls':b.calls}
        class TimeoutRemoval(RecordingBackend):
            def execute(self, cid, budget=None):
                raise runner.ExecutionStopped('controlled timeout', 'READY\n', '', [False,False])
        b = TimeoutRemoval(cleanup_failure=True)
        r = runner.lifecycle(b, IMAGE, b'pass', b'x')
        assert r['status']==r['workload_status']=='timeout' and not r['cleanup_ok'] and Path(r['record_path']).exists()
        record = json.loads(Path(r['record_path']).read_text())
        store = supervisor.Store()
        lock = store.lock(r['job_id'])
        skipped = supervisor.recover(b)
        assert skipped['jobs'][0]['status']=='skipped_active' and b.exists
        lock.close()
        original_identity = b.identity
        b.identity = lambda timeout=10: {'engine_id':'different'}
        mismatch = supervisor.recover(b)
        assert mismatch['jobs'][0]['status']=='unresolved' and b.exists
        b.identity = original_identity
        b.cleanup_failure = False
        retry = supervisor.recover(b)
        assert retry['jobs'][0]['status']=='recovered' and retry['jobs'][0]['prior_outcome']['status']=='timeout'
        again = supervisor.recover(b)
        assert again['jobs']==[] and not b.exists and not Path(r['staging_path']).exists()
        evidence['timeout_cleanup_failure'] = {'result':r, 'record':record, 'skip_active':skipped, 'backend_mismatch':mismatch, 'retry':retry, 'second_recovery':again}
    return evidence

class LifecycleTests(unittest.TestCase):
    def test_failed_create_rpc_remains_unverified(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(runner, 'ROOT', Path(folder)):
            class LostReply(RecordingBackend):
                def call(self, *args, timeout=10):
                    value = super().call(*args, timeout=timeout)
                    if args[0] == 'create':
                        self.exists = False
                        raise runner.BackendError('controlled connection lost before create reply')
                    return value
            b = LostReply()
            r = runner.lifecycle(b, IMAGE, b'pass', b'x')
            self.assertEqual(r['status'], 'launch_error')
            self.assertFalse(r['cleanup_ok'])
            self.assertTrue(Path(r['record_path']).exists())
            self.assertEqual(supervisor.recover(b)['jobs'][0]['status'], 'unresolved')
            b.exists = True
            self.assertEqual(supervisor.recover(b)['jobs'][0]['status'], 'recovered')

    def test_recovery_refuses_foreign_staging_path(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(runner, 'ROOT', Path(folder)):
            b = RecordingBackend(cleanup_failure=True)
            r = runner.lifecycle(b, IMAGE, b'pass', b'x')
            original = json.loads(Path(r['record_path']).read_text())
            sentinel = Path(folder)/'outside'
            sentinel.mkdir()
            (sentinel/'keep').write_text('keep')
            forged = dict(original, staging_path=str(sentinel))
            supervisor.atomic(Path(r['record_path']), forged)
            before = len(b.calls)
            recovery = supervisor.recover(b)
            self.assertEqual(recovery['jobs'][0]['status'], 'unresolved')
            self.assertEqual(len(b.calls), before)
            self.assertEqual((sentinel/'keep').read_text(), 'keep')
            self.assertTrue(Path(r['record_path']).exists())
            supervisor.atomic(Path(r['record_path']), original)
            b.cleanup_failure = False
            self.assertEqual(supervisor.recover(b)['jobs'][0]['status'], 'recovered')

    def test_deadline_create_startup_cleanup_and_recovery(self):
        evidence = fault_cases()
        self.assertTrue(evidence['test_double'])

if __name__ == '__main__':
    unittest.main()
