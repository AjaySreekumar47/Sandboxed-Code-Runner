"""Trusted runner-owned probe. Only executed inside the policy container."""
import json
import os
from pathlib import Path

assert Path('/job/orders.csv').read_text() == 'runner-probe-marker\n'
p = Path('/tmp/probe-marker')
p.write_text('scratch-ok')
assert p.read_text() == 'scratch-ok'
assert sorted(os.listdir('/sys/class/net')) == ['lo']
s = dict(line.split(':', 1) for line in Path('/proc/self/status').read_text().splitlines() if ':' in line)
assert os.getuid() == os.geteuid() == 65534
assert int(s['CapEff'].strip(), 16) == 0
assert s['NoNewPrivs'].strip() == '1'
assert s['Seccomp'].strip() == '2'
# Require observable cgroup v2 limits; do not infer enforcement from accepted flags.
c = Path('/sys/fs/cgroup')
effective = {f: (c / f).read_text().strip() for f in
             ('cpu.max', 'memory.max', 'memory.swap.max', 'pids.max')}
quota, period = map(int, effective['cpu.max'].split())
assert quota / period == 0.5
assert effective['memory.max'] == '134217728'
assert effective['memory.swap.max'] == '0'
assert effective['pids.max'] == '64'
print(json.dumps({'uid': os.getuid(), 'interfaces': ['lo'], 'CapEff': s['CapEff'].strip(),
                  'NoNewPrivs': 1, 'Seccomp': 2, 'effective_cgroups': effective}, sort_keys=True))
print('PREFLIGHT_OK')
