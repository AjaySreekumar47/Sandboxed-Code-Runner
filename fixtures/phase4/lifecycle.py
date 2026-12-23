import json
from pathlib import Path
import subprocess
import sys
import time

spec = json.loads(Path('/job/orders.csv').read_text())
if spec.get('child'):
    child_code = "from pathlib import Path; import time; print('CHILD_READY',flush=True); Path('/tmp/child-ready').write_text('ready'); time.sleep(30)"
    subprocess.Popen([sys.executable, '-I', '-c', child_code])
    deadline = time.monotonic()+3
    while not Path('/tmp/child-ready').exists() and time.monotonic()<deadline:
        time.sleep(.01)
    if not Path('/tmp/child-ready').exists():
        raise RuntimeError('child did not become ready')
print('READY', flush=True)
Path('/tmp/fixture-ready').write_text(spec['token'])
time.sleep(spec['sleep'])
print('COMPLETE', flush=True)
