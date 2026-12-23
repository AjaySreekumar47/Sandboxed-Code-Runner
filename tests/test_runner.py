import copy
import json
from pathlib import Path
import tempfile
import shutil
import unittest
from unittest.mock import patch
import runner

IMAGE = 'python@sha256:' + 'a' * 64
CID = 'b' * 64

class RecordingBackend:
    def __init__(self, exit_code=0, start_failure=False, cleanup_failure=False):
        self.calls = []
        self.exit_code = exit_code
        self.start_failure = start_failure
        self.cleanup_failure = cleanup_failure
        self.exists = False

    def identity(self, timeout=10):
        return {'engine_id': 'recording-backend-only'}

    def call(self, *args, timeout=10):
        self.calls.append(args)
        if args[0] == 'create':
            self.exists = True
            self.job = args[args.index('--label')+1].split('=')[1]
            self.stage = Path(args[args.index('--mount')+1].split('src=')[1].split(',dst=')[0]).parent
            return CID
        if args[0] == 'ps':
            return CID if self.exists else ''
        if args[0] == 'rm':
            if self.cleanup_failure:
                raise runner.BackendError('injected removal failure')
            self.exists = False
            return CID
        raise AssertionError(args)

    def inspect(self, cid, timeout=10):
        assert cid == CID
        return {'Id': CID, 'Name': '/sandbox-'+self.job, 'HostConfig': {'NetworkMode': 'none', 'PidMode': '', 'CgroupnsMode': 'private',
                'ReadonlyRootfs': True, 'Init': True, 'NanoCpus': 500000000,
                'Memory': 134217728, 'MemorySwap': 134217728, 'PidsLimit': 64,
                'CapDrop': ['ALL'], 'SecurityOpt': ['no-new-privileges:true'],
                'LogConfig': {'Type': 'none'},
                'Tmpfs': {'/tmp': 'rw,noexec,nosuid,nodev,size=16777216,mode=1777'}},
                'Config': {'User': '65534:65534', 'Tty': False, 'Image': IMAGE,
                           'Labels': {runner.LABEL: self.job}, 'Entrypoint': ['python3'],
                           'Cmd': ['-I', '-B', '/job/count_categories.py']},
                'Mounts': [{'Source': str(self.stage / n), 'Destination': '/job/' + n,
                            'RW': False, 'Type': 'bind'} for n in ('count_categories.py', 'orders.csv')]}

    def execute(self, cid, budget=None):
        self.calls.append(('execute', cid))
        if self.start_failure:
            raise runner.BackendError('injected start failure after create')
        return (self.exit_code, '' if self.exit_code else '{"books": 2, "tools": 1}\n',
                'fixture requested exit 7\n' if self.exit_code else '', [False, False],
                {'StartedAt': 'recording-backend-only', 'Running': False, 'ExitCode': self.exit_code})

class Tests(unittest.TestCase):
    def setUp(self):
        self.sandbox = tempfile.TemporaryDirectory()
        original_root = runner.ROOT
        root = Path(self.sandbox.name)
        shutil.copytree(original_root/'fixtures', root/'fixtures')
        shutil.copyfile(original_root/'probe.py', root/'probe.py')
        self.root_patch = patch.object(runner, 'ROOT', root)
        self.root_patch.start()
        self.addCleanup(self.sandbox.cleanup)
        self.addCleanup(self.root_patch.stop)

    def job(self, backend):
        originals = [(runner.ROOT / 'fixtures' / n).read_bytes() for n in ('count_categories.py', 'orders.csv')]
        result = runner.lifecycle(backend, IMAGE, *originals)
        self.assertEqual(originals, [(runner.ROOT / 'fixtures' / n).read_bytes() for n in ('count_categories.py', 'orders.csv')])
        if result['cleanup_ok']:
            self.assertFalse(Path(result['staging_path']).exists())
        print(json.dumps({'test_double': True, 'result': result, 'calls': backend.calls}))
        return result

    def test_default_pid_namespace_policy(self):
        args = runner.policy(IMAGE, 'test-job', runner.ROOT)
        self.assertFalse(any(a == '--pid' or a.startswith('--pid=') for a in args))
        self.assertIn('--cgroupns=private', args)
        b = RecordingBackend()
        b.job, b.stage = 'test-job', runner.ROOT
        config = b.inspect(CID)
        runner.verify_config(config, IMAGE, b.job, b.stage)
        for mode in ('host', 'container:' + CID, 'private', None):
            with self.subTest(mode=mode):
                altered = copy.deepcopy(config)
                altered['HostConfig']['PidMode'] = mode
                with self.assertRaises(runner.BackendError):
                    runner.verify_config(altered, IMAGE, b.job, b.stage)
        del config['HostConfig']['PidMode']
        with self.assertRaises(runner.BackendError):
            runner.verify_config(config, IMAGE, b.job, b.stage)

    def test_csv_cleanup(self):
        b = RecordingBackend()
        r = self.job(b)
        self.assertEqual((r['status'], r['exit_code'], r['stdout'], r['stderr']),
                         ('completed', 0, '{"books": 2, "tools": 1}\n', ''))
        self.assertTrue(r['cleanup_ok'])
        self.assertFalse(b.exists)

    def test_exit7_cleanup(self):
        b = RecordingBackend(exit_code=7)
        r = self.job(b)
        self.assertEqual((r['status'], r['exit_code'], r['stdout'], r['stderr']),
                         ('process_error', 7, '', 'fixture requested exit 7\n'))
        self.assertTrue(r['cleanup_ok'])
        self.assertFalse(b.exists)

    def test_start_failure_cleanup_by_id(self):
        b = RecordingBackend(start_failure=True)
        r = self.job(b)
        self.assertEqual(r['status'], 'launch_error')
        self.assertIsNone(r['exit_code'])
        self.assertIn(('rm', '-f', CID), b.calls)
        self.assertTrue(r['cleanup_ok'])
        self.assertFalse(b.exists)

    def test_cleanup_failure_visible(self):
        r = self.job(RecordingBackend(cleanup_failure=True))
        self.assertEqual(r['status'], 'completed')
        self.assertEqual(r['workload_status'], 'completed')
        self.assertFalse(r['cleanup_ok'])
        self.assertFalse(r['cleanup_evidence']['zero_containers'])

    def test_failed_preflight_never_launches_submission(self):
        b = RecordingBackend()
        with patch.object(runner, 'preflight', side_effect=runner.BackendError('unreachable endpoint')):
            r = runner.submit(b, runner.ROOT/'fixtures/count_categories.py', runner.ROOT/'fixtures/orders.csv')
        self.assertEqual(r['status'], 'preflight_error')
        self.assertIsNone(r['exit_code'])
        self.assertEqual(b.calls, [])

    def test_policy_tampering_rejected_before_start(self):
        b = RecordingBackend()
        original = b.inspect
        def altered(cid, timeout=10):
            c = original(cid)
            c['HostConfig']['ReadonlyRootfs'] = False
            return c
        b.inspect = altered
        r = self.job(b)
        self.assertEqual(r['status'], 'launch_error')
        self.assertNotIn(('execute', CID), b.calls)
        self.assertTrue(r['cleanup_ok'])

    def test_cli_exit_is_distinct_from_workload_exit(self):
        import io
        from contextlib import redirect_stdout, redirect_stderr
        import sys
        for code, expected in [(0, 0), (7, 1)]:
            b = RecordingBackend(exit_code=code)
            stdout, stderr = io.StringIO(), io.StringIO()
            with patch.object(runner, 'Docker', return_value=b), patch.object(runner, 'preflight', return_value=(IMAGE, {})), patch.object(sys, 'argv', ['runner.py', 'run', '--script', str(runner.ROOT/'fixtures/count_categories.py'), '--csv', str(runner.ROOT/'fixtures/orders.csv')]), redirect_stdout(stdout), redirect_stderr(stderr):
                self.assertEqual(runner.main(), expected)
            self.assertEqual(json.loads(stdout.getvalue())['exit_code'], code)
            self.assertEqual(len(stdout.getvalue().splitlines()), 1)

    def test_probe_cleanup_failure_propagates_to_submission(self):
        with patch.object(runner, 'preflight', side_effect=runner.ProbeError({'probe': {'cleanup_ok': False}})):
            r = runner.submit(RecordingBackend(), runner.ROOT/'fixtures/count_categories.py', runner.ROOT/'fixtures/orders.csv')
        self.assertFalse(r['cleanup_ok'])
        self.assertEqual(r['status'], 'preflight_error')

    def test_probe_requires_exact_sentinel_and_cleanup(self):
        b = RecordingBackend()
        b.inventory = lambda: {}
        b.call = lambda *args: json.dumps([{'RepoDigests': [IMAGE], 'Os': 'linux', 'Id': 'sha256:test'}])
        good = dict(status='completed', cleanup_ok=True, stdout='{}\nPREFLIGHT_OK\n', stderr='')
        with patch.object(Path, 'read_text', return_value=IMAGE), patch.object(runner, 'lifecycle', return_value=good):
            self.assertEqual(runner.preflight(b)[0], IMAGE)
        for change in ({'stdout': '{}\nPREFLIGHT_OK\nPREFLIGHT_OK\n'}, {'cleanup_ok': False}, {'stderr': 'bad'}, {'status': 'process_error'}):
            bad = dict(good, **change)
            with patch.object(Path, 'read_text', return_value=IMAGE), patch.object(runner, 'lifecycle', return_value=bad):
                with self.assertRaises(runner.BackendError):
                    runner.preflight(b)

if __name__ == '__main__':
    unittest.main()
