"""Sequential bounded resource acceptance under the unchanged runner policy."""
import errno
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import uuid
import runner
from docker_transport import capture, TransportFailure
from phase2_acceptance import Harness as BoundaryHarness, Blocked, require

ROOT = runner.ROOT
FIXTURES = ROOT/'fixtures/phase3'

def cpu_pressure(data, cli_exit):
    quota, period = data['cpu.max'].split()
    require(quota != 'max' and int(quota) * 2 == int(period), 'effective CPU quota mismatch')
    if not data['completed'] or data['deadline']:
        require(cli_exit != 0, 'fixture deadline reported as success')
        raise Blocked('host contention or internal CPU deadline prevented target')
    require(data['process_cpu_seconds'] >= 1 and data['wall_seconds'] < 15, 'invalid CPU target/deadline')
    require(all(data['after'][k] > data['before'][k] for k in ('nr_throttled', 'throttled_usec')), 'saturated run did not increase throttling counters')

def memory_pressure(lines, result):
    require(not any(v.get('marker') == 'MEMORY_FULL_COMPLETE' for v in lines), 'full 160 MiB payload was touched')
    if any(v.get('phase') == 'deadline' for v in lines):
        raise Blocked('memory deadline before meaningful pressure evidence')
    oom = result.get('container_state', {}).get('OOMKilled') is True
    if not oom:
        raise Blocked('missing exact-job OOM evidence; exit code or allocation exception alone is inconclusive')
    require(result['status'] == 'process_error' and result['exit_code'] != 0, 'runner reported success after confirmed OOM')

def tasks_pressure(data):
    require(data['before']['pids.max'] == data['at_measurement']['pids.max'] == '64', 'effective task cap mismatch')
    require(data['at_measurement']['pids.current'] <= 64, 'task count exceeded verified cap')
    if data['deadline'] or data['started'] == 0 or data['live'] != data['started']:
        raise Blocked('deadline or children exited before measurement')
    if data['refusal_errno'] != errno.EAGAIN:
        raise Blocked('no EAGAIN refusal, or another limit interrupted the fixture')
    if data['at_measurement']['pids.events']['max'] <= data['before']['pids.events']['max']:
        raise Blocked('EAGAIN without a matching task-controller event')
    require(data['at_measurement']['pids.current'] == 64 or data['at_measurement'].get('pids.peak') == 64, 'task cap was not reached')
    require(data['reaped'] == data['started'] and data['after_reap']['pids.current'] == data['before']['pids.current'], 'fixture children remain after teardown')

class Harness(BoundaryHarness):
    def __init__(self):
        self.run_id = uuid.uuid4().hex
        self.label = 'sandbox.phase3=' + self.run_id
        self.backend = runner.Docker()
        self.work = Path(tempfile.mkdtemp(prefix='phase3-', dir=ROOT))
        self.report = {'run_id': self.run_id, 'checks': {}, 'jobs': {}, 'correlations': {}}
        self.containers, self.networks, self.jobs = [], [], []
        self.hashes = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in FIXTURES.glob('*.py')}
        self.out = ROOT/'evidence'/('phase3-' + self.run_id)
        self.out.mkdir(parents=True)

    def profile(self, result):
        h = result['inspection']['HostConfig']
        expected = {'NanoCpus': 500000000, 'Memory': 134217728, 'MemorySwap': 134217728, 'PidsLimit': 64}
        for k, v in expected.items():
            require(h.get(k) == v, 'configuration mismatch: ' + k)
        require(result['inspection']['Config']['Labels'][runner.LABEL] == result['job_id'], 'job label mismatch')
        require(result['container_id'] and result['container_state']['StartedAt'], 'missing exact container runtime identity')

    def workload(self, kind, mode, suffix=''):
        name = kind + '-' + mode + suffix
        script = FIXTURES/(kind + '.py')
        data = self.source(name+'.json', json.dumps({'mode': mode, 'run_id': self.run_id}).encode())
        command = [sys.executable, str(ROOT/'runner.py'), 'run', '--script', str(script), '--csv', str(data)]
        started = time.monotonic()
        try:
            code, stdout, stderr, truncated = capture(command, timeout=150)
        except TransportFailure as exc:
            incident = {'supervisor_pid': exc.pid, 'invocation_started_monotonic': started,
                'observed_failure_monotonic': time.monotonic(), 'budget_seconds': 150,
                'diagnostic': str(exc), 'partial_stdout': exc.stdout, 'partial_stderr': exc.stderr,
                'truncated': exc.truncated, 'cleanup_verified': False, 'records': []}
            state = ROOT/'.runner-state'
            for folder in (state, state/'history'):
                for path in folder.glob('*.json'):
                    try:
                        record = json.loads(path.read_text())
                    except (OSError, ValueError):
                        continue
                    if record.get('owner_pid') == exc.pid and record.get('submission_started_monotonic',0) >= started:
                        incident['records'].append({'source': str(path), 'record': record})
                        trace = state/'traces'/(record['job_id']+'.jsonl')
                        if trace.exists():
                            incident['records'][-1]['trace'] = trace.read_text()
            self.report.setdefault('unverified_invocations', {})[name] = incident
            (self.out/(name+'-invocation-failure.json')).write_text(json.dumps(incident,indent=2)+'\n')
            raise RuntimeError('CLI deadline/transport failure; partial output and journal snapshot preserved; cleanup unverified for '+name) from exc
        if any(truncated):
            raise RuntimeError('CLI result exceeds bounded harness capture; cleanup unverified')
        proc = subprocess.CompletedProcess(command, code, stdout, stderr)
        r = json.loads(proc.stdout)
        self.report['jobs'][name] = {'cli_exit': proc.returncode, 'runner_json': r, 'diagnostic': proc.stderr}
        self.jobs.append(r)
        if r.get('preflight') and r['preflight'].get('probe'):
            self.jobs.append(r['preflight']['probe'])
        if r['status'] == 'preflight_error':
            require('policy mismatch' not in r.get('diagnostic', ''), 'configuration mismatch during preflight')
            raise Blocked('preflight unavailable: ' + r.get('diagnostic', ''))
        require(r['cleanup_ok'], 'runner cleanup failed')
        if 'inspection' not in r or 'container_state' not in r:
            raise Blocked('workload could not start or runtime evidence unavailable')
        self.profile(r)
        lines = [json.loads(s) for s in r['stdout'].splitlines()]
        if not lines:
            raise Blocked('fixture produced no cgroup evidence')
        cg = lines[0]
        require(cg['cgroup'].strip() == '0::/', 'unexpected private cgroup path')
        require(cg['cgroup_mount'] and all('ro' in m.split()[5].split(',') for m in cg['cgroup_mount']), 'cgroup mount is not read-only')
        self.report['correlations'][name] = {'job_id': r['job_id'], 'label': runner.LABEL+'='+r['job_id'],
            'container_id': r['container_id'], 'namespace_cgroup': cg['cgroup'], 'before_removal_state': r['container_state']}
        return lines, r, proc.returncode

    @staticmethod
    def normal(r, cli, control=False):
        require(cli == 0 and r['status'] == 'completed' and r['exit_code'] == 0 and not r['stderr'], 'fixture did not complete normally', control)

    def cpu(self):
        for attempt in range(2):
            lines, r, cli = self.workload('cpu', 'control', str(attempt))
            self.normal(r, cli, True)
            control = lines[0]
            quota, period = control['cpu.max'].split()
            require(quota != 'max' and int(quota)*2 == int(period), 'sleep control effective quota mismatch')
            if all(control['after'][k] == control['before'][k] for k in ('nr_throttled', 'throttled_usec')):
                break
        else:
            raise Blocked('sleep baseline throttled on both attempts; host contention comparison invalid')
        lines, r, cli = self.workload('cpu', 'pressure')
        cpu_pressure(lines[0], cli)
        self.normal(r, cli)

    def memory(self):
        control, r, cli = self.workload('memory', 'control')
        self.limits(control[0])
        self.normal(r, cli, True)
        require(control[-1].get('marker') == 'MEMORY_CONTROL_COMPLETE' and control[-1]['payload_bytes'] == 32*1024*1024, '32 MiB control incomplete', True)
        require(not r['container_state']['OOMKilled'] and all(control[-1]['events'][k] == control[0]['events'][k] for k in ('oom', 'oom_kill')), 'control has an OOM observation', True)
        pressure, r, cli = self.workload('memory', 'pressure')
        self.limits(pressure[0])
        memory_pressure(pressure, r)
        require(cli != 0, 'CLI reports success after OOM')
        self.report['memory_cause'] = {'observed_cause': 'State.OOMKilled=true before removal', 'exit_code': r['exit_code'], 'container_id': r['container_id'], 'job_id': r['job_id']}

    @staticmethod
    def limits(data):
        require(data['memory.max'] == '134217728' and data['memory.swap.max'] == '0', 'effective memory/swap mismatch')

    def tasks(self):
        lines, r, cli = self.workload('tasks', 'control')
        c = lines[0]
        require(c['before']['pids.max'] == '64', 'control effective task cap mismatch')
        self.normal(r, cli, True)
        require(c['started'] == c['live'] == c['reaped'] == 2 and not c['deadline'] and c['refusal_errno'] is None, 'two-child control failed', True)
        require(c['at_measurement']['pids.events']['max'] == c['before']['pids.events']['max'] == c['after_reap']['pids.events']['max'], 'control task-limit event increased', True)
        lines, r, cli = self.workload('tasks', 'pressure')
        tasks_pressure(lines[0])
        self.normal(r, cli)

    def run(self):
        try:
            _, report = runner.preflight(self.backend)
            self.report['preflight'] = report
            self.jobs.append(report['probe'])
            self.profile(report['probe'])
            for name, method in [('P3-01', self.cpu), ('P3-02', self.memory), ('P3-03', self.tasks)]:
                try:
                    method()
                    self.report['checks'][name] = {'status': 'PASS'}
                except (Blocked, runner.BackendError, KeyError, OSError) as e:
                    self.report['checks'][name] = {'status': 'BLOCKED', 'diagnostic': str(e)}
                except Exception as e:
                    self.report['checks'][name] = {'status': 'FAIL', 'diagnostic': str(e)}
        except Exception as e:
            for i in range(1, 4):
                self.report['checks'].setdefault('P3-0'+str(i), {'status': 'FAIL' if isinstance(e, AssertionError) else 'BLOCKED', 'diagnostic': str(e)})
        finally:
            self.report['original_hashes'] = dict(self.hashes)
            self.cleanup()
            if self.report.get('unverified_invocations'):
                self.report['teardown']['unverified_invocations'] = list(self.report['unverified_invocations'])
                self.report['teardown']['errors'].append('Timed-out/failed CLI invocation cleanup remains unverified; inspect preserved invocation evidence and use lock-protected recovery')
            (self.out/'report.json').write_text(json.dumps(self.report, indent=2)+'\n')
            print(json.dumps({'checks': self.report['checks'], 'evidence': str(self.out/'report.json')}))
        return 0 if all(c['status']=='PASS' for c in self.report['checks'].values()) and not self.report['teardown']['errors'] else 1

if __name__ == '__main__':
    sys.exit(Harness().run())
