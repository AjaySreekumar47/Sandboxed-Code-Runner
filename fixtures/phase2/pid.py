import json
from pathlib import Path
import subprocess
import sys
import time

OUTSIDE = '__OUTSIDE__'
INSIDE = '__INSIDE__'
def tokens():
    seen = []
    for p in Path('/proc').glob('[0-9]*/cmdline'):
        try:
            seen.extend(p.read_bytes().split(b'\0'))
        except (OSError, ProcessLookupError):
            pass
    return seen

child = subprocess.Popen([sys.executable, '-I', '-c', 'import time; time.sleep(15)', INSIDE])
try:
    deadline = time.monotonic() + 2
    own = False
    while time.monotonic() < deadline:
        seen = tokens()
        own = INSIDE.encode() in seen
        if own:
            break
        time.sleep(0.02)
    print(json.dumps({'own_child': own, 'outside_visible': OUTSIDE.encode() in seen}))
finally:
    child.terminate()
    child.wait(timeout=3)
