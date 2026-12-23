"""Phase 4 live lifecycle acceptance; fault injection stays in trusted tests."""
import hashlib
import json
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import uuid
import runner
from phase2_acceptance import Harness as BoundaryHarness, Blocked, require

ROOT = runner.ROOT
FIXTURES = ROOT/'fixtures/phase4'

class Harness(BoundaryHarness):
    def __init__(self):
        self.run_id = uuid.uuid4().hex
        self.label = 'sandbox.phase4='+self.run_id
        self.backend = runner.Docker()
        self.work = Path(tempfile.mkdtemp(prefix='phase4-', dir=ROOT))
        self.out = ROOT/'evidence'/('phase4-'+self.run_id)
        self.out.mkdir(parents=True)
        self.report = {'run_id':self.run_id, 'checks':{}, 'jobs':{}, 'subcases':{}, 'recovery':{}}
        self.jobs, self.containers, self.networks, self.processes = [], [], [], []
        self.hashes = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in FIXTURES.glob('*.py')}

    def launch(self, name, fixture='lifecycle', seconds=30, **spec):
        spec['token'] = self.run_id+'-'+name
        data = self.source(name+'.json', json.dumps(spec).encode())
        cmd = [sys.executable, 'runner.py', 'run', '--script', str(FIXTURES/(fixture+'.py')),
               '--csv', str(data), '--budget-seconds', str(seconds)]
        started = time.monotonic()
        p = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        handle = {'process':p, 'started':started, 'name':name, 'token':spec['token']}
        self.processes.append(handle)
        return handle

    def finish(self, h, expected='completed', timeout=45, control=False):
        p = h['process']
        stdout, stderr = p.communicate(timeout=timeout)
        finished = time.monotonic()
        result = json.loads(stdout)
        evidence = {'cli_exit':p.returncode, 'runner_json':result, 'diagnostic':stderr,
                    'cli_started_monotonic':h['started'], 'observed_finished_monotonic':finished,
                    'total_cli_seconds':finished-h['started'],
                    'observed_submission_seconds':finished-result.get('submission_started_monotonic',finished)}
        if 'record_observed_monotonic' in h:
            evidence['record_observed_monotonic'] = h['record_observed_monotonic']
            evidence['observed_record_to_finish_seconds'] = finished-h['record_observed_monotonic']
        self.report['jobs'][h['name']] = evidence
        self.jobs.append(result)
        if result.get('preflight') and result['preflight'].get('probe'):
            self.jobs.append(result['preflight']['probe'])
        require(result['status'] != 'preflight_error', 'preflight unavailable', True)
        require(result['cleanup_ok'], 'job cleanup failed')
        require(result['status']==expected and result['workload_status']==expected, 'wrong workload outcome', control)
        require(p.returncode == (0 if expected=='completed' else 1), 'incorrect CLI exit')
        require(result['inspection']['HostConfig']['LogConfig']['Type']=='none', 'daemon retention enabled')
        self.absent(result)
        return result, evidence

    def absent(self, r):
        labeled = self.backend.call('ps','-aq','--no-trunc','--filter','label='+runner.LABEL+'='+r['job_id'])
        ids = self.backend.call('ps','-aq','--no-trunc').split()
        evidence = {'job_id':r['job_id'], 'container_id':r.get('container_id'), 'label_remaining':labeled,
                    'exact_id_absent':r.get('container_id') not in ids,
                    'staging_path':r['staging_path'], 'staging_absent':not Path(r['staging_path']).exists()}
        self.report['subcases'].setdefault('absence',[]).append(evidence)
        require(not labeled and evidence['exact_id_absent'] and evidence['staging_absent'], 'job residue')

    def ready(self, h):
        deadline = time.monotonic()+15
        p = h['process']
        while time.monotonic()<deadline and p.poll() is None:
            for path in (ROOT/'.runner-state').glob('*.json'):
                if len(path.stem)!=32:
                    continue
                try:
                    record = json.loads(path.read_text())
                except (OSError, ValueError):
                    continue
                if record.get('owner_pid')!=p.pid or not record.get('container_id'):
                    continue
                try:
                    spec = json.loads((Path(record['staging_path'])/'orders.csv').read_text())
                    if spec.get('token') != h['token']:
                        continue
                except (OSError, ValueError):
                    continue
                h.setdefault('record_observed_monotonic',time.monotonic())
                h['record'] = record
                cid = record['container_id']
                try:
                    c = self.backend.inspect(cid)
                    if not c['State']['Running']:
                        continue
                    token = self.backend.call('exec', cid, 'python3','-c', "from pathlib import Path; p=Path('/tmp/fixture-ready'); print(p.read_text() if p.exists() else '')", timeout=2)
                    if token==h['token']:
                        self.report['subcases'][h['name']+'-before'] = {'record':record,'running_inspection':c,'observed_ready_monotonic':time.monotonic()}
                        return record
                except runner.BackendError:
                    pass
            time.sleep(.02)
        raise Blocked('could not establish running workload and exact fixture-ready token for '+h['name'])

    def timeout(self):
        r, ev = self.finish(self.launch('short-control', sleep=.1), control=True)
        require(r['stdout']=='READY\nCOMPLETE\n' and r['exit_code']==0, 'short sleeper control', True)
        h = self.launch('long-timeout', seconds=5, sleep=30)
        self.ready(h)
        r, ev = self.finish(h, 'timeout', timeout=13)
        require(r['stdout']=='READY\n' and 'COMPLETE' not in r['stdout'], 'timeout markers')
        require(ev['observed_submission_seconds']<=12, 'submission timeout bound exceeded')

    def output(self):
        control, _ = self.finish(self.launch('output-control',fixture='output', stdout=16, stderr=16), control=True)
        require(control['exit_code']==0, 'short-output prerequisite', True)
        lengths=[]
        for name, out, err in [('below',65535,7),('exact',65536,7),('above',65537,7),
                               ('stderr-above',7,65537),('alternating',262144,262144)]:
            r, ev = self.finish(self.launch(name,fixture='output', stdout=out, stderr=err))
            for i, (stream, produced, base) in enumerate((('stdout',out,65),('stderr',err,97))):
                expected = bytes(base+(j%26) for j in range(min(produced,65536)))
                actual = r[stream].encode('ascii')
                require(actual==expected and r['truncated'][i]==(produced>65536), 'wrong prefix/stream/truncation')
                lengths.append({'fixture':name,'stream':stream,'produced':produced,'retained':len(actual),'truncated':r['truncated'][i]})
            require(r['exit_code']==0, 'output workload exit')
        self.report['output_counts'] = lengths

    def recover(self, name):
        p = subprocess.run([sys.executable,'runner.py','recover'],cwd=ROOT,capture_output=True,text=True,timeout=15)
        r = json.loads(p.stdout)
        self.report['recovery'][name] = {'cli_exit':p.returncode,'report':r,'diagnostic':p.stderr}
        require(p.returncode==0, 'recovery failed')
        return r

    def interruption(self):
        r, ev = self.finish(self.launch('normal-child',sleep=0,child=True))
        require(r['exit_code']==0 and r['stdout']=='CHILD_READY\nREADY\nCOMPLETE\n', 'normal child result')
        require(ev['observed_submission_seconds']<30, 'child survived until independent completion')
        h = self.launch('timeout-child',seconds=5,sleep=30,child=True)
        self.ready(h)
        r, ev = self.finish(h,'timeout',timeout=13)
        require(r['stdout']=='CHILD_READY\nREADY\n' and ev['observed_submission_seconds']<=12, 'timeout child markers/bound')
        h = self.launch('graceful-signal',sleep=30)
        self.ready(h)
        signal_sent = time.monotonic()
        h['process'].send_signal(signal.SIGTERM)
        r, ev = self.finish(h,'interrupted',timeout=7)
        require(r['stdout']=='READY\n' and r['signal_handled_monotonic'] is not None, 'graceful signal not handled')
        require(ev['observed_finished_monotonic']-r['signal_handled_monotonic']<=7, 'graceful interruption bound')
        self.report['subcases']['graceful_signal'] = {'sent_monotonic':signal_sent,'handled_monotonic':r['signal_handled_monotonic']}
        a = self.launch('abrupt-A',sleep=30)
        ar = self.ready(a)
        b = self.launch('active-B',sleep=12)
        br = self.ready(b)
        a['process'].kill()
        aout,aerr = a['process'].communicate(timeout=3)
        require(a['process'].returncode == -signal.SIGKILL,'wrong test supervisor killed')
        self.report['subcases']['abrupt_signal'] = {'supervisor_pid':a['process'].pid,'returncode':a['process'].returncode,'record':ar,'stdout':aout,'stderr':aerr}
        recovered = self.recover('after-A-kill')
        by_id = {j['job_id']:j for j in recovered['jobs']}
        require(by_id[ar['job_id']]['status']=='recovered' and by_id[ar['job_id']]['cleanup_ok'], 'A not recovered')
        require(by_id[br['job_id']]['status']=='skipped_active','recovery did not skip active B')
        self.absent(ar)
        b_state = self.backend.inspect(br['container_id'])
        require(b_state['State']['Running'] and Path(br['staging_path']).exists() and Path(ROOT/'.runner-state'/(br['job_id']+'.json')).exists(),'recovery changed B')
        self.report['subcases']['B-preserved'] = {'container_id':br['container_id'],'inspection':b_state,'staging_exists':True,'record_exists':True}
        second = self.recover('second-while-B-active')
        require(any(j['job_id']==br['job_id'] and j['status']=='skipped_active' for j in second['jobs']),'second recovery touched B')
        r, ev = self.finish(b,timeout=20)
        require(r['stdout']=='READY\nCOMPLETE\n','B did not complete normally')
        final = self.recover('after-B-complete')
        require(not any(j['job_id'] in (ar['job_id'],br['job_id']) for j in final['jobs']),'recovery not idempotent')

    def run(self):
        try:
            _, p = runner.preflight(self.backend)
            self.report['preflight'] = p
            self.jobs.append(p['probe'])
            # Existing repository recording backend + injected clock, isolated state.
            sys.path.insert(0,str(ROOT/'tests'))
            from test_phase4 import fault_cases
            self.report['fault_injection'] = fault_cases()
            for check, method in [('P4-01',self.timeout),('P4-02',self.output),('P4-03',self.interruption)]:
                try:
                    method()
                    self.report['checks'][check] = {'status':'PASS'}
                except (Blocked,runner.BackendError) as e:
                    self.report['checks'][check] = {'status':'BLOCKED','diagnostic':str(e)}
                except Exception as e:
                    self.report['checks'][check] = {'status':'FAIL','diagnostic':str(e)}
        except Exception as e:
            for i in range(1,4):
                self.report['checks'].setdefault('P4-0'+str(i),{'status':'FAIL' if isinstance(e, AssertionError) else 'BLOCKED','diagnostic':str(e)})
        finally:
            for h in self.processes:
                p = h['process']
                if p.poll() is None:
                    p.terminate()
                    try:
                        p.communicate(timeout=7)
                    except subprocess.TimeoutExpired:
                        p.kill(); p.communicate(timeout=2)
                if 'record' in h:
                    r = h['record']
                    if r['job_id'] not in [j['job_id'] for j in self.jobs]:
                        self.jobs.append(dict(r,cleanup_ok=True))
            try:
                self.report['final_recovery'] = self.recover('final-teardown')
            except Exception as e:
                self.report['recovery_error'] = str(e)
                for c in self.report['checks'].values():
                    if c['status']=='PASS':
                        c.update(status='FAIL',diagnostic='final recovery failed')
            self.report['original_hashes'] = dict(self.hashes)
            self.cleanup()
            (self.out/'report.json').write_text(json.dumps(self.report,indent=2)+'\n')
            print(json.dumps({'checks':self.report['checks'],'evidence':str(self.out/'report.json')}))
        return 0 if all(c['status']=='PASS' for c in self.report['checks'].values()) and not self.report['teardown']['errors'] else 1

if __name__ == '__main__':
    sys.exit(Harness().run())
