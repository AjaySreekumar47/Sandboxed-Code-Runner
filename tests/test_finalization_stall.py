import fcntl
import os
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import docker_transport
import runner
import supervisor
from test_runner import RecordingBackend, IMAGE

# Trusted finite host-side CLI double, never a submitted job.
HOLDER = "import os,time; pid=os.fork(); time.sleep(3) if pid==0 else time.sleep(30)"
REAL_POPEN = subprocess.Popen

class FinalizationStallTests(unittest.TestCase):
    def test_original_posix_timeout_uses_unbounded_reap(self):
        processes=[]
        def spawn(*args,**kwargs):
            p=REAL_POPEN(*args,**kwargs)
            processes.append(p)
            original=p.wait
            def guarded_wait(timeout=None):
                if timeout is None:
                    raise RuntimeError('unbounded reap wait reached')
                return original(timeout=timeout)
            p.wait=guarded_wait
            return p
        try:
            with patch.object(subprocess,'Popen',side_effect=spawn):
                with self.assertRaisesRegex(RuntimeError,'unbounded reap'):
                    subprocess.run([sys.executable,'-c','import time; time.sleep(3)'],capture_output=True,timeout=.05)
        finally:
            for p in processes:
                if p.poll() is None: p.kill()
                REAL_POPEN.wait(p,timeout=1)

    def test_inherited_pipe_and_helper_are_bounded(self):
        start=time.monotonic()
        with self.assertRaises(docker_transport.TransportFailure):
            docker_transport.capture([sys.executable,'-c',HOLDER],timeout=.1)
        self.assertLess(time.monotonic()-start,1)

    def test_probe_cleanup_timeout_retains_usable_record_and_fails_closed(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(runner,'ROOT',Path(folder)):
            root=Path(folder)
            (root/'image.lock').write_text(IMAGE)
            (root/'probe.py').write_text('# trusted probe fixture')
            class Backend(RecordingBackend):
                identities=0
                stalled=True
                def identity(self,timeout=10):
                    self.identities+=1
                    if self.stalled and self.identities>1:
                        with patch.object(docker_transport.subprocess,'Popen',side_effect=lambda argv,**kw: REAL_POPEN([sys.executable,'-c',HOLDER],**kw)):
                            runner.Docker().call('info',timeout=timeout)
                    return super().identity(timeout)
                def inventory(self): return {}
                def call(self,*args,timeout=10):
                    if args[:2]==('image','inspect'):
                        return json.dumps([{'RepoDigests':[IMAGE],'Os':'linux','Id':IMAGE}])
                    return super().call(*args,timeout=timeout)
                def execute(self,cid,budget=None):
                    return 0,'{}\nPREFLIGHT_OK\n','',[False,False],{'StartedAt':'test-double','Running':False,'ExitCode':0}
            b=Backend()
            original=runner.lifecycle
            start=time.monotonic()
            with patch.object(runner,'lifecycle',side_effect=lambda *a,**kw: original(*a,**kw,grace=.15)):
                with self.assertRaises(runner.ProbeError) as error:
                    runner.preflight(b)
            self.assertLess(time.monotonic()-start,1.5)
            result=error.exception.report['probe']
            self.assertEqual(result['status'],'completed')
            self.assertEqual(result['exit_code'],0)
            self.assertFalse(result['cleanup_ok'])
            self.assertTrue(Path(result['record_path']).exists())
            self.assertTrue(Path(result['staging_path']).exists())
            b.stalled=False
            recovery=supervisor.recover(b)
            self.assertEqual(recovery['jobs'][0]['status'],'recovered')
            self.assertFalse(Path(result['staging_path']).exists())

    def test_failed_reap_does_not_add_unbounded_wait(self):
        processes=[]
        waits=[]
        def spawn(*args,**kwargs):
            p=REAL_POPEN(*args,**kwargs)
            processes.append(p)
            def blocked_reap(timeout=None):
                waits.append(timeout)
                if timeout is None: raise AssertionError('unbounded reap')
                raise subprocess.TimeoutExpired(p.args,timeout)
            p.wait=blocked_reap
            return p
        try:
            start=time.monotonic()
            with patch.object(docker_transport.subprocess,'Popen',side_effect=spawn):
                with self.assertRaises(docker_transport.TransportFailure):
                    docker_transport.capture([sys.executable,'-c','import time; time.sleep(3)'],timeout=.05)
            self.assertLess(time.monotonic()-start,.8)
            self.assertEqual(waits,[])
        finally:
            for p in processes:
                if p.poll() is None: p.kill()
                REAL_POPEN.wait(p,timeout=1)

    def test_blocked_signal_does_not_block_caller_or_retain_owner_lock(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(runner,'ROOT',Path(folder)):
            store=supervisor.Store()
            owner=store.lock('f'*32)
            real_killpg=os.killpg
            def slow_signal(pid,sig):
                time.sleep(1)
                return real_killpg(pid,sig)
            started=time.monotonic()
            with patch.object(docker_transport.os,'killpg',side_effect=slow_signal):
                with self.assertRaises(docker_transport.TransportFailure) as error:
                    docker_transport.capture([sys.executable,'-c','import time; time.sleep(3)'],timeout=.05)
            self.assertLess(time.monotonic()-started,.8)
            requests=error.exception.pending_terminations
            self.assertTrue(requests)
            owner.close()
            contender=store.lock('f'*32)
            self.assertIsNotNone(contender)
            contender.close()
            deadline=time.monotonic()+2
            while any(docker_transport.still_running(item) for item in requests) and time.monotonic()<deadline:
                time.sleep(.01)
            for item in requests:
                try: os.waitpid(item['pid'],os.WNOHANG)
                except ChildProcessError: pass
            self.assertFalse(any(docker_transport.still_running(item) for item in requests))

    def test_unfinished_cli_termination_retains_recovery_record(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(runner,'ROOT',Path(folder)):
            child=REAL_POPEN([sys.executable,'-c','import time; time.sleep(3)'])
            try:
                b=RecordingBackend()
                b.pending_terminations=[docker_transport.process_identity(child.pid)]
                result=runner.lifecycle(b,IMAGE,b'pass',b'x')
                self.assertEqual(result['status'],'completed')
                self.assertFalse(result['cleanup_ok'])
                record=json.loads(Path(result['record_path']).read_text())
                self.assertTrue(record['termination_requests'])
                self.assertTrue(Path(result['record_path']).exists())
                child.terminate(); child.wait(timeout=1)
                self.assertEqual(supervisor.recover(b)['jobs'][0]['status'],'recovered')
                self.assertFalse(Path(result['record_path']).exists())
            finally:
                if child.poll() is None: child.kill()
                child.wait(timeout=1)

    def test_registry_lock_is_bounded(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(runner,'ROOT',Path(folder)):
            store=supervisor.Store()
            with (store.root/'registry.lock').open('a') as lock:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                start=time.monotonic()
                with self.assertRaises(supervisor.Expired):
                    supervisor.Store(supervisor.Budget(.1))
                self.assertLess(time.monotonic()-start,.8)

    def test_pending_record_survives_history_commit_failure(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(runner,'ROOT',Path(folder)):
            b=RecordingBackend(cleanup_failure=True)
            r=runner.lifecycle(b,IMAGE,b'pass',b'x')
            store=supervisor.Store()
            record=json.loads(Path(r['record_path']).read_text())
            original=supervisor.atomic
            def failing(path,data):
                if path.parent==store.history: raise OSError('controlled history fsync failure')
                return original(path,data)
            with patch.object(supervisor,'atomic',side_effect=failing):
                with self.assertRaises(OSError): store.archive(record)
            self.assertTrue(store.path(record['job_id']).exists())
            b.cleanup_failure=False
            self.assertEqual(supervisor.recover(b)['jobs'][0]['status'],'recovered')

if __name__=='__main__': unittest.main()
