import json
import os
import socket

ADDRESS = '__ADDRESS__'
PORT = 38241
result = {'interfaces': sorted(os.listdir('/sys/class/net'))}
try:
    with socket.create_connection((ADDRESS, PORT), timeout=2) as s:
        result.update(connected=True, received=s.recv(256).decode())
except OSError as e:
    result.update(connected=False, errno=e.errno, timeout=isinstance(e, TimeoutError))
print(json.dumps(result))
