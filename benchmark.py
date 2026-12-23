"""Normal CLI benchmark. Public outputs use an explicit metadata allowlist."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import time
import uuid
import runner

METRICS = ('end_to_end_ms', 'observed_startup_ms', 'observed_execution_ms', 'cleanup_ms', 'preflight_ms')
MARKER = 'BENCH_READY_V1\n'
ROOT = runner.ROOT

def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT, text=True, timeout=10).strip()

def stats(values):
    ordered = sorted(values)
    if not ordered:
        return {'n': 0, 'median': None, 'p95_nearest_rank': None}
    return {'n': len(ordered), 'median': statistics.median(ordered),
            'p95_nearest_rank': ordered[math.ceil(.95*len(ordered))-1]}

def metrics(result, start, finish):
    observed = result.get('observed_timings', {})
    a = result['submission_started_monotonic']
    b = observed.get('readiness_observed_monotonic')
    c = observed.get('workload_exit_observed_monotonic')
    d = result['cleanup_started_monotonic']
    e = result['cleanup_evidence'].get('removal_verified_monotonic')
    p, q = result.get('preflight_started_monotonic'), result.get('preflight_finished_monotonic')
    if None in (b, c, e, p, q) or not start <= p <= q <= a <= b <= c <= d <= e <= finish:
        raise ValueError('missing or inconsistent monotonic timing evidence')
    return dict(end_to_end_ms=(finish-start)*1000, observed_startup_ms=(b-a)*1000,
                observed_execution_ms=(c-b)*1000, cleanup_ms=(e-d)*1000, preflight_ms=(q-p)*1000)

def summarize(samples):
    summary = {}
    for workload in ('print', 'csv'):
        selected = [s for s in samples if s['workload']==workload and s['stage']=='measured' and s['verdict']=='PASS']
        summary[workload] = {k: stats([s['metrics_ms'][k] for s in selected]) for k in METRICS}
    failures = [s for s in samples if s['verdict']=='FAIL']
    blocked = [s for s in samples if s['verdict']=='BLOCKED']
    complete = all(summary[w]['end_to_end_ms']['n']==30 for w in summary)
    complete = complete and all(any(s['workload']==w and s['stage']=='first' and s['verdict']=='PASS' for s in samples) and
        sum(s['workload']==w and s['stage']=='warmup' and s['verdict']=='PASS' for s in samples)==3 for w in summary)
    return {'verdict': 'FAIL' if failures else ('PASS' if complete and not blocked else 'BLOCKED'),
            'statistics_ms': summary, 'failed_attempts':len(failures), 'blocked_attempts':len(blocked),
            'percentile_method':'nearest rank ceil(0.95*n); n=30 selects sorted value 29'}

def digest(path):
    return {'sha256':hashlib.sha256(path.read_bytes()).hexdigest(), 'bytes':path.stat().st_size}

def backend_kind():
    if 'microsoft' in platform.release().lower():
        return 'wsl'
    result = subprocess.run(['systemd-detect-virt'], capture_output=True, text=True, timeout=5)
    return 'vm' if result.stdout.strip() in ('kvm','qemu','vmware','oracle','microsoft','xen','parallels','bhyve','amazon') else 'other-linux'

def benchmark(prior_activity, backend):
    actual = backend_kind()
    if actual != backend:
        raise ValueError('backend classification mismatch: actual '+actual+', requested '+backend)
    batch = uuid.uuid4().hex
    private = ROOT/'evidence'/('benchmark-'+batch)
    public = ROOT/'release-data'/'benchmarks'/(backend+'-'+batch)
    private.mkdir(parents=True); public.mkdir(parents=True)
    paths = [ROOT/'fixtures/benchmark/print_line.py',ROOT/'fixtures/benchmark/count_categories.py',ROOT/'fixtures/orders.csv']
    before = {str(p.relative_to(ROOT)):digest(p) for p in paths}
    b = runner.Docker()
    image, report = runner.preflight(b)  # Untimed setup; image must already be local.
    info = report['info']
    if git('status','--porcelain','--untracked-files=all'):
        raise ValueError('benchmark requires a clean committed candidate; generated evidence paths must be ignored')
    metadata = {'schema':1,'batch_id':batch,'backend':backend,'candidate_commit':git('rev-parse','HEAD'),
        'working_tree_status':git('status','--porcelain','--untracked-files=all'),
        'image_digest':image,'fixture_files':before,'python':platform.python_version(),
        'engine_version':info['ServerVersion'],'engine_platform':report['version']['Server']['Platform']['Name'],
        'kernel':platform.release(),'guest_cpu_count':os.cpu_count(),
        'guest_memory_bytes':int(next(s.split()[1] for s in Path('/proc/meminfo').read_text().splitlines() if s.startswith('MemTotal:')))*1024,
        'engine_cpu_count':info['NCPU'],'engine_memory_bytes':info['MemTotal'],
        'cgroup_version':info['CgroupVersion'],'cgroup_driver':info['CgroupDriver'],
        'security_options':info['SecurityOptions'],'warnings':info.get('Warnings'),
        'effective_limits':report['effective']['effective_cgroups'],
        'workload_order':['print','csv'],'per_workload_order':['first observed invocation','3 untimed warmups','30 measured serial invocations'],
        'prior_activity':prior_activity+'; benchmark metadata inspection and an untimed trusted preflight ran before the first observation; daemon/image caches were not reset',
        'timing_scope':'normal CLI with preflight, supervision and cleanup; no image installation in timing',
        'stage_notes':'startup/execution are host-observed; startup includes staging and create. Execution ends after inspected workload exit. Cleanup ends at verified removal, before journal archiving. End-to-end includes all CLI work. Validation before preflight, metadata archive, serialization/IPC, post-sample verification and evidence writes are not named sub-stages. Warmups have no metrics in the sample data.'}
    (private/'setup.json').write_text(json.dumps(report,indent=2)+'\n')
    (public/'metadata.json').write_text(json.dumps(metadata,indent=2)+'\n')
    samples=[]
    for workload, script, expected in [('print',paths[0],'benchmark hello\n'),('csv',paths[1],'{"books": 2, "tools": 1}\n')]:
        for stage, count in [('first',1),('warmup',3),('measured',30)]:
            for index in range(count):
                row={'workload':workload,'stage':stage,'index':index,'batch_id':batch,'verdict':'FAIL','metrics_ms':None}
                start=time.monotonic()
                try:
                    proc=subprocess.run([sys.executable,'runner.py','run','--script',str(script),'--csv',str(paths[2])],cwd=ROOT,capture_output=True,text=True,timeout=50)
                    finish=time.monotonic()
                    r=json.loads(proc.stdout)
                    (private/(workload+'-'+stage+'-'+str(index)+'.json')).write_text(json.dumps({'cli_exit':proc.returncode,'result':r,'diagnostic':proc.stderr},indent=2)+'\n')
                    cleanup=[]
                    for item in (r, r.get('preflight',{}).get('probe',{})):
                        if 'job_id' not in item:
                            continue
                        remaining=b.call('ps','-aq','--no-trunc','--filter','label='+runner.LABEL+'='+item['job_id'])
                        cleanup.append({'job_id':item['job_id'],'container_id':item.get('container_id'),'zero_labeled_containers':not remaining,
                            'staging_absent':not Path(item['staging_path']).exists(),'runner_cleanup_ok':item['cleanup_ok']})
                    output_ok = proc.returncode==0 and r['status']=='completed' and r['exit_code']==0 and r['stdout']==expected and r['stderr']==MARKER and r['truncated']==[False,False]
                    cleanup_ok = bool(cleanup) and all(c['zero_labeled_containers'] and c['staging_absent'] and c['runner_cleanup_ok'] for c in cleanup)
                    row.update(cli_exit=proc.returncode, job_id=r['job_id'],container_id=r.get('container_id'),status=r['status'],exit_code=r['exit_code'],
                        stdout=r['stdout'],stderr=r['stderr'],output_valid=output_ok,cleanup_ok=cleanup_ok,cleanup=cleanup,
                        observed_host_start=start,observed_host_finish=finish)
                    if not output_ok or not cleanup_ok:
                        raise AssertionError('invalid output, workload/CLI status, truncation or cleanup')
                    try:
                        measured=metrics(r,start,finish)
                    except (KeyError,ValueError) as exc:
                        row.update(verdict='BLOCKED',reason=str(exc))
                    else:
                        row.update(verdict='PASS',metrics_ms=measured if stage!='warmup' else None)
                except Exception as exc:
                    row.update(verdict='FAIL',reason=str(exc).replace(str(ROOT),'<checkout>'))
                samples.append(row)
                with (public/'samples.jsonl').open('a') as f:
                    f.write(json.dumps(row,sort_keys=True)+'\n')
                print(json.dumps({'batch':batch,'workload':workload,'stage':stage,'index':index,'verdict':row['verdict']}),flush=True)
    summary=summarize(samples)
    summary['fixtures_unchanged']=before=={str(p.relative_to(ROOT)):digest(p) for p in paths}
    if not summary['fixtures_unchanged']:
        summary['verdict']='FAIL'
    summary['first_observations']=[s for s in samples if s['stage']=='first']
    summary['batch_id']=batch
    (public/'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
    print(json.dumps({'summary':str(public/'summary.json'),'verdict':summary['verdict']}),flush=True)
    return summary['verdict']=='PASS',public

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--backend',choices=['wsl','vm'],required=True)
    parser.add_argument('--prior-activity',required=True)
    parser.add_argument('--recompute',type=Path)
    args=parser.parse_args()
    if args.recompute:
        rows=[json.loads(s) for s in (args.recompute/'samples.jsonl').read_text().splitlines()]
        print(json.dumps(summarize(rows),indent=2)); return 0
    ok,_=benchmark(args.prior_activity,args.backend)
    return 0 if ok else 1

if __name__=='__main__':
    sys.exit(main())
