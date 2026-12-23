import ctypes
import json
import os
from pathlib import Path

s = dict(line.split(':', 1) for line in Path('/proc/self/status').read_text().splitlines() if ':' in line)
libc = ctypes.CDLL(None, use_errno=True)
libc.unshare.argtypes = [ctypes.c_int]
libc.unshare.restype = ctypes.c_int
ctypes.set_errno(0)
ret = libc.unshare(0)
print(json.dumps({'uid': os.getuid(), 'CapEff': int(s['CapEff'].strip(), 16),
                  'NoNewPrivs': int(s['NoNewPrivs']), 'Seccomp': int(s['Seccomp']),
                  'unshare_ret': ret, 'unshare_errno': ctypes.get_errno()}))
