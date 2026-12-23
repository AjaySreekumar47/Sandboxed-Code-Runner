"""Verify an exact candidate commit in a fresh Linux checkout; no publishing."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import uuid
import benchmark
import runner

ROOT=runner.ROOT

def run(command, path, timeout=240):
    proc=subprocess.run(command,cwd=ROOT,capture_output=True,text=True,timeout=timeout)
    path.write_text(proc.stdout+'\nSTDERR:\n'+proc.stderr)
    return {'command':command,'cli_exit':proc.returncode,'log':str(path.relative_to(ROOT))}

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--candidate',required=True)
    parser.add_argument('--backend',choices=['wsl','vm'],required=True)
    parser.add_argument('--prior-activity',default='No additional daemon activity reported; no cold-cache claim.')
    args=parser.parse_args()
    out=ROOT/'evidence'/('release-verification-'+uuid.uuid4().hex)
    out.mkdir(parents=True)
    record={'candidate':args.candidate,'requested_backend':args.backend,'actual_backend':benchmark.backend_kind(),'checks':{},'commands':[]}
    try:
        if record['actual_backend']!=args.backend:
            raise RuntimeError('BLOCKED: a conventional Ubuntu VM is required for VM verification; current environment is '+record['actual_backend'])
        if 'ID=ubuntu' not in Path('/etc/os-release').read_text():
            raise RuntimeError('BLOCKED: Ubuntu guest required')
        if benchmark.git('rev-parse','HEAD')!=args.candidate or benchmark.git('status','--porcelain','--untracked-files=all'):
            raise AssertionError('candidate commit or clean working tree mismatch')
        unexpected=[]
        for name in ('.runner-state','.runner-staging'):
            if (ROOT/name).exists():
                unexpected.append(name)
        if any(p for p in (ROOT/'evidence').iterdir() if p!=out):
            unexpected.append('prior evidence')
        if unexpected:
            raise AssertionError('not a fresh checkout: '+', '.join(unexpected))
        before={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in (ROOT/'fixtures').rglob('*') if p.is_file()}
        record['initial_fixture_hashes']=before
        for name,command in [('preflight',[sys.executable,'runner.py','preflight']),
            ('demo',[sys.executable,'runner.py','run','--script','fixtures/count_categories.py','--csv','fixtures/orders.csv']),
            ('local',[sys.executable,'-m','unittest','discover','-s','tests','-v']),
            ('phase1',[sys.executable,'acceptance.py']),('phase2',[sys.executable,'phase2_acceptance.py']),
            ('phase3',[sys.executable,'phase3_acceptance.py']),('phase4',[sys.executable,'phase4_acceptance.py'])]:
            result=run(command,out/(name+'.txt'))
            record['commands'].append(result)
            if result['cli_exit']:
                raise AssertionError(name+' verification command failed')
            if name=='demo':
                text=(out/'demo.txt').read_text().split('\nSTDERR:\n')[0]
                demo=json.loads(text)
                if demo['stdout']!='{"books": 2, "tools": 1}\n' or demo['stderr'] or demo['exit_code']!=0 or not demo['cleanup_ok']:
                    raise AssertionError('CSV demo contract failed')
            if name=='local':
                record['local_test_log']=result['log']
        record['checks'].update({f'P1-0{i}':'PASS' for i in range(1,7)})
        for phase in ('phase2','phase3','phase4'):
            path=sorted((ROOT/'evidence').glob(phase+'-*/report.json'),key=lambda p:p.stat().st_mtime)[-1]
            data=json.loads(path.read_text())
            record['checks'].update({k:v['status'] for k,v in data['checks'].items()})
            if any(v['status']!='PASS' for v in data['checks'].values()):
                raise AssertionError(phase+' has non-passing verdicts')
        ok,public=benchmark.benchmark(args.prior_activity+'; Fresh '+args.backend+' clone: README prerequisites and pinned image already installed, then preflight, CSV demo, local suite and Phase 1-4 regressions',args.backend)
        record['benchmark_public_path']=str(public.relative_to(ROOT))
        record['benchmark_verdict']='PASS' if ok else 'FAIL'
        b=runner.Docker()
        record['cleanup']={'test_containers':b.call('ps','-aq','--no-trunc','--filter','label='+runner.LABEL),
            'control_containers':{f'phase{i}':b.call('ps','-aq','--no-trunc','--filter','label=sandbox.phase'+str(i)) for i in (2,3,4)},
            'control_networks':{f'phase{i}':b.call('network','ls','-q','--no-trunc','--filter','label=sandbox.phase'+str(i)) for i in (2,3,4)},
            'staging_paths':[p.name for p in (ROOT/'.runner-staging').iterdir()],
            'unresolved_records':[p.name for p in (ROOT/'.runner-state').glob('*.json') if len(p.stem)==32]}
        cleanup=record['cleanup']
        after={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in (ROOT/'fixtures').rglob('*') if p.is_file()}
        record['fixtures_unchanged']=before==after
        record['working_tree_status']=benchmark.git('status','--porcelain','--untracked-files=all')
        record['expected_generated_paths']=['evidence/','release-data/','.runner-state/','.runner-staging/','__pycache__/']
        if not ok or cleanup['test_containers'] or any(cleanup['control_containers'].values()) or any(cleanup['control_networks'].values()) or cleanup['staging_paths'] or cleanup['unresolved_records'] or not record['fixtures_unchanged'] or record['working_tree_status']:
            raise AssertionError('benchmark, teardown, fixture integrity or working tree check failed')
        record['verdict']='PASS'
    except Exception as exc:
        record.update(verdict='BLOCKED' if str(exc).startswith('BLOCKED:') else 'FAIL',diagnostic=str(exc))
    (out/'record.json').write_text(json.dumps(record,indent=2)+'\n')
    print(json.dumps({'verdict':record['verdict'],'record':str(out/'record.json')}))
    return 0 if record['verdict']=='PASS' else 1

if __name__=='__main__':
    sys.exit(main())
