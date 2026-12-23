import json
from pathlib import Path
import os

spec = json.loads(Path('/job/orders.csv').read_text())
def pattern(size, offset, base):
    return bytes(base + (i % 26) for i in range(offset, offset+size))
totals = [spec['stdout'], spec['stderr']]
offsets = [0, 0]
while offsets != totals:
    for i in (0, 1):
        n = min(4096, totals[i]-offsets[i])
        if n:
            chunk = pattern(n, offsets[i], 65 if i == 0 else 97)
            while chunk:
                sent = os.write(i+1, chunk)
                offsets[i] += sent
                chunk = chunk[sent:]
