import sys
sys.stderr.write('BENCH_READY_V1\n')
sys.stderr.flush()
import csv
import json
from collections import Counter

with open('/job/orders.csv', newline='', encoding='utf-8') as source:
    counts = Counter(row['category'] for row in csv.DictReader(source))
print(json.dumps(counts, sort_keys=True))
