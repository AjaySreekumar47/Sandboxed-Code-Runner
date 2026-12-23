"""Harmless live acceptance suite; writes JSON evidence, exits nonzero if blocked."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import runner

out = runner.ROOT / 'evidence'
out.mkdir(exist_ok=True)

def save(name, obj):
    (out / name).write_text(json.dumps(obj, indent=2) + '\n')

class StartFault(runner.Docker):
    def execute(self, cid, budget=None):
        raise runner.BackendError('controlled injected start failure after create')

def main():
    b = runner.Docker()
    try:
        image, report = runner.preflight(b)
        save('live-preflight.json', report)
    except Exception as e:
        save('live-preflight.json', {'status': 'BLOCKED', 'diagnostic': str(e)})
        print('Live P1-01/02/03/05/06 BLOCKED:', e, file=sys.stderr)
        return 1
    csv = runner.ROOT / 'fixtures/orders.csv'
    paths = [csv, runner.ROOT/'fixtures/count_categories.py', runner.ROOT/'fixtures/exit7.py']
    before = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    results = []
    for name, script in [('csv', paths[1]), ('exit7', paths[2])]:
        proc = subprocess.run([sys.executable, 'runner.py', 'run', '--script', str(script), '--csv', str(csv)], capture_output=True, text=True, timeout=180, cwd=runner.ROOT)
        r = json.loads(proc.stdout)
        assert proc.returncode == (0 if name == 'csv' else 1)
        save('live-' + name + '.json', {'cli_exit': proc.returncode, 'result': r, 'diagnostic': proc.stderr})
        results.append(r)
    # Calls the same CLI entry point with a backend whose only fault is start.
    from unittest.mock import patch
    fault = StartFault()
    with patch.object(runner, 'preflight', return_value=(image, report)), patch.object(runner, 'Docker', return_value=fault), patch.object(sys, 'argv', ['runner.py', 'run', '--script', str(paths[1]), '--csv', str(csv)]):
        from contextlib import redirect_stdout, redirect_stderr
        import io
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            cli_exit = runner.main()
        r = json.loads(stdout.getvalue())
        save('live-start-fault.json', {'cli_exit': cli_exit, 'result': r, 'diagnostic': stderr.getvalue()})
        results.append(r)
    env = dict(os.environ, DOCKER_HOST='tcp://127.0.0.1:1')
    env.pop('DOCKER_CONTEXT', None)
    start = time.monotonic()
    p = subprocess.run([sys.executable, 'runner.py', 'run', '--script', str(paths[1]), '--csv', str(csv)], env=env, capture_output=True, text=True, timeout=45, cwd=runner.ROOT)
    unreachable = json.loads(p.stdout)
    save('unreachable.json', {'cli_exit': p.returncode, 'elapsed_seconds': time.monotonic()-start, 'result': unreachable, 'diagnostic': p.stderr})
    cleanup = []
    probes = [r['preflight']['probe'] for r in results[:2]]
    for r in [report['probe'], *probes, *results]:
        cleanup.append({'job_id': r['job_id'], 'remaining': b.call('ps', '-aq', '--filter', 'label='+runner.LABEL+'='+r['job_id']), 'staging_absent': not Path(r['staging_path']).exists()})
    unchanged = before == {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    save('live-cleanup.json', {'jobs': cleanup, 'inputs_unchanged': unchanged, 'input_hashes': before})
    assert results[0]['status'] == 'completed' and results[0]['stdout'] == '{"books": 2, "tools": 1}\n' and results[0]['stderr'] == ''
    assert results[1]['status'] == 'process_error' and results[1]['exit_code'] == 7 and results[1]['stderr'] == 'fixture requested exit 7\n' and results[1]['stdout'] == ''
    assert cli_exit != 0 and results[2]['status'] == 'launch_error' and results[2]['exit_code'] is None
    assert p.returncode != 0 and unreachable['status'] == 'preflight_error' and unreachable['exit_code'] is None and p.stderr
    assert unchanged and all(not c['remaining'] and c['staging_absent'] for c in cleanup)
    assert all(r['cleanup_ok'] for r in results)
    print('Live checks passed; also run unittest for the recording-backend fail-closed assertion.')
    return 0

if __name__ == '__main__':
    sys.exit(main())
