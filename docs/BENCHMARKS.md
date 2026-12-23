# Benchmarks

All samples measure the normal CLI with trusted preflight, supervision and
verified cleanup. Image installation is outside timing. Each workload has a
separate first observation, three warmups and 30 measured serial invocations.
Warmups are validated but have no reported metrics; they and the first
observations are excluded from measured statistics. Both batches have 68 passed
invocations, zero failures and zero blocked samples. Median and nearest-rank p95
were recomputed from the original raw numeric observations. For 30 measured
samples, p95 selects sorted observation 29. No speed threshold is imposed.

The tested development source and pinned image are recorded in every dataset's
metadata. Those runtime/harness bytes are unchanged in this publication; see
[provenance](../VERIFIED-SOURCE.json). Numeric metrics and known fixture output
were retained exactly. Public samples omit machine paths, job/container IDs,
absolute monotonic anchors and raw daemon/recovery data. Validation and cleanup
booleans summarize the retained private job/probe checks.

These are separate environment observations, not a controlled backend-only speed
comparison. Host workloads were not quiesced; daemon/image caches were not reset.
The first observation is not a claim of a cold daemon or image cache.

## QEMU/WHPX VM

Ubuntu Server 24.04.4 amd64, QEMU 11.2.0/WHPX, 2 vCPUs, 2048 MiB allocated RAM (2,063,187,968 guest-visible bytes), 40 GiB virtual disk. Kernel 6.8.0-163-generic, Python 3.12.3, Engine 29.10.2, cgroup v2/systemd. Setup, preflights, demo, local tests and all live regressions preceded the batch.

| Metric, ms | Print median | Print p95 | CSV median | CSV p95 |
|---|---:|---:|---:|---:|
| End-to-end | 1462.800 | 1742.957 | 1529.102 | 1735.054 |
| Observed startup | 307.230 | 436.112 | 302.215 | 347.979 |
| Observed execution | 62.115 | 86.417 | 134.628 | 187.181 |
| Cleanup | 184.115 | 235.821 | 185.535 | 231.372 |
| Preflight | 850.781 | 984.946 | 841.786 | 950.151 |

Separate first end-to-end observations: print 1434.143 ms; CSV 1501.003 ms.

Data: [metadata](../benchmark-data/qemu-whpx/metadata.json), [raw samples](../benchmark-data/qemu-whpx/samples.jsonl), [summary](../benchmark-data/qemu-whpx/summary.json).

## WSL 2

Ubuntu on WSL 2.5.10.0, kernel 6.6.87.2-microsoft-standard-WSL2, Python 3.12.3, Docker Desktop 4.43.2 / Engine 28.3.2, cgroup v2/cgroupfs, 12 reported CPUs and 8,140,308,480 bytes of memory. Fresh same-source checkout; existing daemon/image available. The QEMU guest was powered off first. No older-commit samples were reused.

| Metric, ms | Print median | Print p95 | CSV median | CSV p95 |
|---|---:|---:|---:|---:|
| End-to-end | 4128.113 | 4726.914 | 4303.899 | 4696.826 |
| Observed startup | 892.273 | 1059.434 | 898.377 | 1091.094 |
| Observed execution | 97.378 | 132.445 | 216.397 | 253.183 |
| Cleanup | 622.123 | 859.230 | 647.769 | 783.659 |
| Preflight | 2399.875 | 2867.773 | 2431.510 | 2800.843 |

Separate first end-to-end observations: print 5102.796 ms; CSV 4241.200 ms.

Data: [metadata](../benchmark-data/wsl2/metadata.json), [raw samples](../benchmark-data/wsl2/samples.jsonl), [summary](../benchmark-data/wsl2/summary.json).

## Recompute or repeat

From the repository root, recompute the committed samples without Docker:

```sh
python3 benchmark.py --backend vm --prior-activity recompute --recompute benchmark-data/qemu-whpx
python3 benchmark.py --backend wsl --prior-activity recompute --recompute benchmark-data/wsl2
```

On an installed local Docker backend, from a clean committed source checkout:

```sh
python3 benchmark.py --backend vm --prior-activity 'Describe actual setup and earlier workloads'
```

Use `--backend wsl` for WSL. Backend classification is checked. New batches receive
new IDs and preserve every attempt. Generated `evidence/` is private; generated
`release-data/` must be reviewed before sharing. The committed `benchmark-data/`
directories are an explicit sanitized dataset, not a copy of those directories.

Startup spans post-preflight preparation through observation of a flushed marker
from the benchmark fixture. Observed execution ends after inspected exit; cleanup
ends at verified container/staging removal. Preflight is measured separately.
Journal archive, serialization and IPC are outside named sub-stages but inside
end-to-end; independent post-sample checks occur between invocations. Sub-stages
need not sum to end-to-end. See [measurement boundaries](LIFECYCLE.md#benchmark-boundaries).
