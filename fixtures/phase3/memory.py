import json
from pathlib import Path
import sys
import time

c = Path('/sys/fs/cgroup')
mode = json.loads(Path('/job/orders.csv').read_text())['mode']
def events():
    return {k: int(v) for k, v in (line.split() for line in (c/'memory.events').read_text().splitlines())}
print(json.dumps({'phase': 'before', 'mode': mode, 'memory.max': (c/'memory.max').read_text().strip(),
                  'memory.swap.max': (c/'memory.swap.max').read_text().strip(), 'events': events(),
                  'cgroup': Path('/proc/self/cgroup').read_text(),
                  'cgroup_mount': [s for s in Path('/proc/self/mountinfo').read_text().splitlines() if ' - cgroup2 ' in s]}), flush=True)
retained = []
deadline = time.monotonic() + 10
count = 4 if mode == 'control' else 20
for i in range(count):
    if time.monotonic() >= deadline:
        print(json.dumps({'phase': 'deadline', 'chunks': len(retained)}), flush=True)
        sys.exit(2)
    chunk = bytearray(8 * 1024 * 1024)
    for offset in range(0, len(chunk), 4096):
        chunk[offset] = 1
    retained.append(chunk)
print(json.dumps({'phase': 'complete', 'marker': 'MEMORY_CONTROL_COMPLETE' if mode == 'control' else 'MEMORY_FULL_COMPLETE',
                  'chunks': len(retained), 'payload_bytes': sum(map(len, retained)), 'events': events()}), flush=True)
