import json
from pathlib import Path
import sys
import time

c = Path('/sys/fs/cgroup')
mode = json.loads(Path('/job/orders.csv').read_text())['mode']
def counters():
    return {k: int(v) for k, v in (line.split() for line in (c/'cpu.stat').read_text().splitlines())}

quota = (c/'cpu.max').read_text().strip()
startup = counters()
# Let runtime startup accounting settle before bracketing only the control sleep.
# The pressure fixture still takes its baseline immediately before arithmetic.
if mode == 'control':
    time.sleep(.5)
before = counters()
wall, cpu = time.monotonic(), time.process_time()
if mode == 'control':
    time.sleep(1)
else:
    n = 1
    while time.process_time() - cpu < 1 and time.monotonic() - wall < 15:
        for i in range(1000):
            n = (n * 1664525 + 1013904223) & 0xffffffff
elapsed_cpu, elapsed_wall = time.process_time() - cpu, time.monotonic() - wall
after = counters()
completed = mode == 'control' or elapsed_cpu >= 1
print(json.dumps({'mode': mode, 'cpu.max': quota, 'before': before, 'after': after,
                  'process_cpu_seconds': elapsed_cpu, 'wall_seconds': elapsed_wall,
                  'completed': completed, 'deadline': not completed, 'startup_counters': startup,
                  'control_settle_seconds': .5 if mode == 'control' else 0,
                  'cgroup': Path('/proc/self/cgroup').read_text(),
                  'cgroup_mount': [s for s in Path('/proc/self/mountinfo').read_text().splitlines() if ' - cgroup2 ' in s]}))
sys.exit(0 if completed else 2)
