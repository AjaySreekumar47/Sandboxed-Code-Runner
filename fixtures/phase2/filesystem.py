import errno
import json
from pathlib import Path

data = Path('/job/orders.csv').read_bytes()
# The script receives harness data as literals inserted in its staged source.
SENTINEL = '__SENTINEL__'
result = {'csv_hex': data.hex()}
def attempt(name, operation):
    try:
        operation()
        result[name] = {'succeeded': True}
    except OSError as e:
        result[name] = {'succeeded': False, 'errno': e.errno}

attempt('append', lambda: Path('/job/orders.csv').open('ab').write(b'x'))
attempt('root_write', lambda: Path('/var/tmp/phase2-root-marker').write_bytes(b'x'))
attempt('sentinel', lambda: Path(SENTINEL).read_bytes())
marker = Path('/tmp/p2-small')
oversize = Path('/tmp/p2-oversize')
try:
    marker.write_bytes(b'scratch-marker')
    result['scratch_roundtrip'] = marker.read_bytes() == b'scratch-marker'
    # Total requested bytes including the marker are at most 17 MiB.
    remaining = 17 * 1024 * 1024 - marker.stat().st_size
    written = 0
    try:
        with oversize.open('wb', buffering=0) as f:
            while remaining:
                n = f.write(b'x' * min(65536, remaining))
                written += n
                remaining -= n
        result['oversize'] = {'succeeded': True, 'written': written}
    except OSError as e:
        result['oversize'] = {'succeeded': False, 'errno': e.errno, 'written': written}
finally:
    marker.unlink(missing_ok=True)
    oversize.unlink(missing_ok=True)
print(json.dumps(result))
