"""Phase 2 harmless live boundary checks; controls never enter the runner CLI."""
import errno
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
import runner

ROOT = runner.ROOT
FIXTURES = ROOT / 'fixtures' / 'phase2'
CSV = b'category\nbooks\ntools\nbooks\n'

class Blocked(RuntimeError):
    pass

def require(condition, message, control=False):
    if not condition:
        raise (Blocked if control else AssertionError)(message)

class Harness:
    def __init__(self):
        self.run_id = uuid.uuid4().hex
        self.label = 'sandbox.phase2=' + self.run_id
        self.backend = runner.Docker()
        self.work = Path(tempfile.mkdtemp(prefix='phase2-', dir=ROOT))
        self.work.chmod(0o755)
        self.report = {'run_id': self.run_id, 'checks': {}, 'controls': {}, 'jobs': {}, 'resources': []}
        self.containers = []
        self.networks = []
        self.jobs = []
        self.hashes = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in FIXTURES.glob('*.py')}
        self.out = ROOT / 'evidence' / ('phase2-' + self.run_id)
        self.out.mkdir(parents=True)

    def source(self, name, data):
        p = self.work / name
        p.write_bytes(data)
        self.hashes[str(p)] = hashlib.sha256(data).hexdigest()
        return p

    def helper(self, name, code, changes=(), args=()):
        stage = self.work / name
        stage.mkdir()
        stage.chmod(0o755)
        (stage / 'count_categories.py').write_text(code)
        (stage / 'orders.csv').write_bytes(CSV)
        command = runner.policy(self.image, uuid.uuid4().hex, stage)
        for old, new in changes:
            if old:
                command.remove(old)
            if new:
                command.insert(1, new)
        command[1:1] = ['--label', self.label]
        command.extend(args)
        for source in stage.iterdir():
            self.hashes[str(source)] = hashlib.sha256(source.read_bytes()).hexdigest()
        cid = self.backend.call(*command)
        self.containers.append(cid)
        inspection = self.backend.inspect(cid)
        self.report['controls'][name] = {'container_id': cid, 'inspection': self.fields(inspection)}
        return cid

    @staticmethod
    def fields(c):
        return {k: c[k] for k in ('Id', 'Config', 'HostConfig', 'Mounts', 'NetworkSettings')}

    def execute(self, name, cid):
        code, out, err, truncated, state = self.backend.execute(cid)
        self.report['controls'][name]['execution'] = {'exit_code': code, 'stdout': out, 'stderr': err, 'state': state}
        require(code == 0 and not err and not any(truncated), name + ' control failed', True)
        return json.loads(out)

    def start(self, cid):
        self.backend.call('start', cid)

    def job(self, name, code):
        script = self.source(name + '.py', code.encode())
        csv = self.source(name + '.csv', CSV)
        # Normal CLI only: no additional mounts, privileges, or control switches.
        p = subprocess.run([sys.executable, 'runner.py', 'run', '--script', str(script), '--csv', str(csv)],
                           cwd=ROOT, capture_output=True, text=True, timeout=150)
        result = json.loads(p.stdout)
        self.report['jobs'][name] = {'cli_exit': p.returncode, 'runner_json': result, 'diagnostic': p.stderr}
        self.jobs.append(result)
        if result.get('preflight') and result['preflight'].get('probe'):
            self.jobs.append(result['preflight']['probe'])
        require(result['status'] != 'preflight_error', 'job preflight unavailable', True)
        require(p.returncode == 0 and result['status'] == 'completed' and result['exit_code'] == 0,
                'fixture execution failed: ' + result['stderr'])
        require(result['cleanup_ok'] and not result['stderr'], 'job cleanup/stderr failed')
        return json.loads(result['stdout']), result['inspection']

    def filesystem(self):
        sentinel = self.source('outside-sentinel', ('sentinel-' + self.run_id).encode())
        csv = self.source('approved.csv', CSV)
        self.report['filesystem_host_control'] = {'sentinel': sentinel.read_text(), 'csv_hex': csv.read_bytes().hex(),
                                                  'hashes': dict(self.hashes)}
        require(csv.read_bytes() == CSV and sentinel.read_bytes(), 'host read control', True)
        control = self.helper('writable-root', "from pathlib import Path\nimport json\np=Path('/var/tmp/phase2-root-marker')\np.write_bytes(b'x')\nprint(json.dumps({'written':p.read_bytes()==b'x'}))\np.unlink()\n",
                              [('--read-only', None)])
        require(self.execute('writable-root', control)['written'], 'writable root control', True)
        code = (FIXTURES/'filesystem.py').read_text().replace('__SENTINEL__', str(sentinel))
        r, inspect = self.job('filesystem', code)
        require(r['csv_hex'] == CSV.hex(), 'CSV bytes differ')
        require(not r['append']['succeeded'] and r['append']['errno'] in (errno.EROFS, errno.EACCES), 'CSV append allowed')
        require(inspect['HostConfig']['ReadonlyRootfs'] and not r['root_write']['succeeded'] and r['root_write']['errno'] == errno.EROFS, 'root write boundary')
        mounts = {m['Destination']: m for m in inspect['Mounts']}
        require(not mounts['/job/orders.csv']['RW'], 'CSV mount writable')
        require('size=16777216' in inspect['HostConfig']['Tmpfs']['/tmp'], 'tmpfs size mismatch')
        require(r['scratch_roundtrip'], 'scratch roundtrip failed')
        require(not r['oversize']['succeeded'] and r['oversize']['errno'] == errno.ENOSPC, 'scratch did not fill with ENOSPC')
        require(not r['sentinel']['succeeded'] and r['sentinel']['errno'] in (errno.ENOENT, errno.EACCES), 'sentinel accessible')

    def network(self):
        network = self.backend.call('network', 'create', '--label', self.label, 'phase2-' + self.run_id)
        self.networks.append(network)
        self.report['resources'].append({'network_id': network})
        marker = 'net-' + self.run_id
        server_code = '''import socket,json,time
from pathlib import Path
s=socket.socket()
s.settimeout(45)
s.bind(('0.0.0.0',38241))
s.listen(3)
Path('/tmp/ready').write_text('ready')
seen=[]
for i in range(2):
    c,addr=s.accept()
    with c: c.sendall(MARKER.encode())
    seen.append(addr[0])
    Path('/tmp/seen').write_text(json.dumps(seen))
time.sleep(60)
'''.replace('MARKER', repr(marker))
        server = self.helper('tcp-server', server_code, [('--network=none', '--network=' + network)])
        self.start(server)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            ready = self.backend.call('exec', server, 'python3', '-c', "from pathlib import Path; print(Path('/tmp/ready').exists())")
            if ready == 'True':
                break
            time.sleep(.05)
        require(ready == 'True', 'server readiness', True)
        address = next(iter(self.backend.inspect(server)['NetworkSettings']['Networks'].values()))['IPAddress']
        peer_code = "import socket,json\nwith socket.create_connection((" + repr(address) + ",38241),timeout=2) as s: print(json.dumps({'marker':s.recv(256).decode(),'ip':s.getsockname()[0]}))\n"
        peer_ips = []
        for suffix in ('before', 'after'):
            name = 'tcp-peer-' + suffix
            peer = self.helper(name, peer_code, [('--network=none', '--network=' + network)])
            observation = self.execute(name, peer)
            peer_ips.append(observation['ip'])
            require(observation['marker'] == marker, 'peer marker mismatch', True)
            if suffix == 'before':
                r, inspect = self.job('network', (FIXTURES/'network.py').read_text().replace('__ADDRESS__', address))
        require(inspect['HostConfig']['NetworkMode'] == 'none', 'job network mode')
        require(r['interfaces'] == ['lo'] and not r['connected'], 'job network access succeeded')
        require(r.get('timeout') or r.get('errno') in (errno.ENETUNREACH, errno.EHOSTUNREACH), 'ambiguous network failure', True)
        seen = json.loads(self.backend.call('exec', server, 'python3', '-c', "from pathlib import Path; print(Path('/tmp/seen').read_text())"))
        self.report['network_observations'] = {'server_ip': address, 'control_ips': peer_ips, 'server_seen': seen}
        require(seen == peer_ips, 'server observed unintended connections')

    def pid(self):
        outside, inside = 'outside-' + self.run_id, 'inside-' + self.run_id
        sleeper = self.helper('sleeper', 'import time\ntime.sleep(90)\n', args=[outside])
        self.start(sleeper)
        peer_code = '''import json
from pathlib import Path
seen=[]
for p in Path('/proc').glob('[0-9]*/cmdline'):
    try: seen.extend(p.read_bytes().split(b'\\0'))
    except OSError: pass
print(json.dumps({'outside_visible': TOKEN.encode() in seen}))
'''.replace('TOKEN', repr(outside))
        for suffix in ('before', 'after'):
            name = 'pid-peer-' + suffix
            peer = self.helper(name, peer_code, [(None, '--pid=container:' + sleeper)])
            require(self.execute(name, peer)['outside_visible'], 'PID peer cannot see sleeper', True)
            require(self.backend.inspect(sleeper)['State']['Running'], 'sleeper not alive', True)
            if suffix == 'before':
                code = (FIXTURES/'pid.py').read_text().replace('__OUTSIDE__', outside).replace('__INSIDE__', inside)
                r, inspect = self.job('pid', code)
        require(r['own_child'], 'own child not observable', True)
        require(not r['outside_visible'], 'outside PID token visible')
        require(inspect['HostConfig']['PidMode'] == '', 'default PID mode changed')

    def seccomp(self):
        code = (FIXTURES/'seccomp.py').read_text()
        control = self.helper('seccomp-unconfined', code, [(None, '--security-opt=seccomp=unconfined')])
        c = self.execute('seccomp-unconfined', control)
        require(c['unshare_ret'] == 0, 'unshare(0) positive control failed', True)
        require(c['uid'] == 65534 and c['CapEff'] == 0 and c['NoNewPrivs'] == 1 , 'control identity/profile mismatch', True)
        opts = self.report['controls']['seccomp-unconfined']['inspection']['HostConfig']['SecurityOpt']
        require(set(opts) == {'seccomp=unconfined', 'no-new-privileges:true'}, 'control security options mismatch', True)
        r, inspect = self.job('seccomp', code)
        require(r['uid'] != 0 and r['CapEff'] == 0 and r['NoNewPrivs'] == 1 and r['Seccomp'] == 2, 'job identity/profile mismatch')
        require(r['unshare_ret'] == -1 and r['unshare_errno'] == errno.EPERM, 'unshare(0) was not blocked')
        require(inspect['HostConfig']['SecurityOpt'] == ['no-new-privileges:true'], 'job seccomp options changed')

    def cleanup(self):
        errors, evidence = [], {}
        try:
            evidence['inputs_unchanged'] = all(hashlib.sha256(Path(p).read_bytes()).hexdigest() == digest for p, digest in self.hashes.items())
            require(evidence['inputs_unchanged'], 'original fixture changed')
        except Exception as e:
            errors.append(str(e))
        # Reconcile by run label too, including creates whose ID response was lost.
        try:
            ids = self.backend.call('ps', '-aq', '--no-trunc', '--filter', 'label=' + self.label).split()
            for cid in set(ids + self.containers):
                self.backend.call('rm', '-f', cid)
            evidence['containers_remaining'] = self.backend.call('ps', '-aq', '--no-trunc', '--filter', 'label=' + self.label)
            require(not evidence['containers_remaining'], 'helper containers remain')
        except Exception as e:
            errors.append(str(e))
        evidence['jobs'] = []
        for r in self.jobs:
            try:
                remaining = self.backend.call('ps', '-aq', '--no-trunc', '--filter', 'label=' + runner.LABEL + '=' + r['job_id'])
                if remaining:
                    errors.append('runner left job containers: ' + r['job_id'])
                    for cid in remaining.split():
                        self.backend.call('rm', '-f', cid)
                stage = Path(r['staging_path']) if 'staging_path' in r else None
                if stage and stage.exists():
                    errors.append('runner left staging: ' + str(stage))
                    require(stage.resolve().parent == (ROOT/'.runner-staging').resolve() and stage.name.startswith('sandbox-'+r['job_id']+'-'), 'refusing unowned staging cleanup')
                    for source in stage.iterdir():
                        source.chmod(0o600)
                    shutil.rmtree(stage)
                remaining = self.backend.call('ps', '-aq', '--no-trunc', '--filter', 'label=' + runner.LABEL + '=' + r['job_id'])
                absent = stage is None or not stage.exists()
                evidence['jobs'].append({'job_id': r['job_id'], 'remaining': remaining, 'staging_absent': absent})
                require(not remaining and absent and r['cleanup_ok'], 'job cleanup expectation violated')
            except Exception as e:
                errors.append(str(e))
        try:
            ids = self.backend.call('network', 'ls', '-q', '--no-trunc', '--filter', 'label=' + self.label).split()
            for nid in set(ids + self.networks):
                self.backend.call('network', 'rm', nid)
            evidence['networks_remaining'] = self.backend.call('network', 'ls', '-q', '--no-trunc', '--filter', 'label=' + self.label)
            require(not evidence['networks_remaining'], 'test network remains')
        except Exception as e:
            errors.append(str(e))
        try:
            shutil.rmtree(self.work)
            evidence['temporary_path'] = str(self.work)
            evidence['temporary_absent'] = not self.work.exists()
        except Exception as e:
            errors.append(str(e))
        evidence['errors'] = errors
        self.report['teardown'] = evidence
        if errors:
            for check in self.report['checks'].values():
                if check['status'] == 'PASS':
                    check.update(status='FAIL', diagnostic='cleanup failed')

    def run(self):
        try:
            self.image, preflight = runner.preflight(self.backend)
            self.report['preflight'] = preflight
            self.jobs.append(preflight['probe'])
            for check, method in [('P2-01', self.filesystem), ('P2-02', self.network), ('P2-03', self.pid), ('P2-04', self.seccomp)]:
                try:
                    method()
                    self.report['checks'][check] = {'status': 'PASS'}
                except Blocked as e:
                    self.report['checks'][check] = {'status': 'BLOCKED', 'diagnostic': str(e)}
                except runner.BackendError as e:
                    self.report['checks'][check] = {'status': 'BLOCKED', 'diagnostic': str(e)}
                except Exception as e:
                    self.report['checks'][check] = {'status': 'FAIL', 'diagnostic': str(e)}
        except Exception as e:
            for i in range(1, 5):
                self.report['checks'].setdefault('P2-0'+str(i), {'status': 'BLOCKED', 'diagnostic': str(e)})
        finally:
            self.cleanup()
            (self.out/'report.json').write_text(json.dumps(self.report, indent=2)+'\n')
            print(json.dumps({'checks': self.report['checks'], 'evidence': str(self.out/'report.json')}))
        return 0 if all(c['status'] == 'PASS' for c in self.report['checks'].values()) and not self.report['teardown']['errors'] else 1

if __name__ == '__main__':
    sys.exit(Harness().run())
