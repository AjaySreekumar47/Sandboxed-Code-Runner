import errno
import json
from pathlib import Path
import shutil
import subprocess
import time

c = Path('/sys/fs/cgroup')
mode = json.loads(Path('/job/orders.csv').read_text())['mode']
def snapshot():
    return {'pids.max': (c/'pids.max').read_text().strip(), 'pids.current': int((c/'pids.current').read_text()),
            'pids.events': {k: int(v) for k, v in (line.split() for line in (c/'pids.events').read_text().splitlines())},
            'pids.peak': int((c/'pids.peak').read_text()) if (c/'pids.peak').exists() else None}

children = []
result = {'mode': mode, 'before': snapshot(), 'refusal_errno': None, 'deadline': False,
          'cgroup': Path('/proc/self/cgroup').read_text(),
          'cgroup_mount': [s for s in Path('/proc/self/mountinfo').read_text().splitlines() if ' - cgroup2 ' in s]}
deadline = time.monotonic() + 8
try:
    sleep = shutil.which('sleep')
    if not sleep:
        raise RuntimeError('native sleep executable unavailable')
    for i in range(2 if mode == 'control' else 64):
        if time.monotonic() >= deadline:
            result['deadline'] = True
            break
        try:
            children.append(subprocess.Popen([sleep, '15']))
        except OSError as e:
            result['refusal_errno'] = e.errno
            break
    result.update(started=len(children), live=sum(p.poll() is None for p in children), at_measurement=snapshot())
finally:
    for child in children:
        if child.poll() is None:
            child.terminate()
    for child in children:
        child.wait(timeout=3)
    result['reaped'] = len(children)
    result['after_reap'] = snapshot()
print(json.dumps(result))
