# Draft v0.1.0-rc.1

Proposed first public release of **Sandboxed Code Runner** for
`AjaySreekumar47/Sandboxed-Code-Runner`. Not published.

The CLI runs one caller-approved Python script and CSV in a disposable Docker
container with a verified fixed policy, bounded streams, execution budgets,
durable recovery records and job-scoped cleanup. MIT licensed; copyright (c)
2026 AJAY SREEKUMAR.

## Verified source and behavior

Live-tested development source:
`88e0ac215915dadddcd1a1c5ff19d8dd0057b5e5`.
Pinned image:
`python@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14`.

The public publication commit adds documentation and sanitized evidence to
unchanged verified runtime/fixture/harness bytes. See
[source provenance](VERIFIED-SOURCE.json) and [verification](docs/VERIFICATION.md).
Incident-specific tools and private development history are excluded.

Ubuntu 24.04.4 / QEMU 11.2.0 / WHPX, with 2 vCPUs and 2 GiB RAM, passed:

- The trusted preflight, exact CSV demo and 31 local tests.
- Ten consecutive additional live preflights with verified cleanup.
- All Phase 1, 2 and 4 checks, plus two complete Phase 3 suites.
- Fixture/source integrity and absence of job/control containers, control
  networks, staging paths and unresolved records in the new verification checkouts.

Kernel `6.8.0-163-generic`, Docker Engine 29.10.2 and cgroup v2/systemd were used.
A separate matching-source WSL 2 benchmark used Engine 28.3.2 and cgroup
v2/cgroupfs. Each backend passed all 68 benchmark invocations: one first
observation, three warmups and 30 measured serial invocations per workload.

## End-to-end benchmark results

| Environment | Workload | First, ms | Median, ms | p95, ms |
|---|---|---:|---:|---:|
| QEMU/WHPX VM | Print-and-exit | 1434.143 | 1462.800 | 1742.957 |
| QEMU/WHPX VM | CSV counting | 1501.003 | 1529.102 | 1735.054 |
| WSL 2 | Print-and-exit | 5102.796 | 4128.113 | 4726.914 |
| WSL 2 | CSV counting | 4241.200 | 4303.899 | 4696.826 |

First observations and warmups are excluded from measured statistics. Nearest-rank
p95 selects sorted value 29 of 30. Every headline statistic was recomputed from
the [public raw samples](docs/BENCHMARKS.md). These include normal preflight,
supervision and cleanup. There is no cold-cache or controlled backend-only speed
comparison claim; engine versions and resource allocations differ.

## Scope and limitations

Containers share the Linux kernel. The trusted supervisor's Docker access is a
host privilege; jobs receive no Docker socket or credentials. Passing these
controls is not a proof against every hostile workload or kernel vulnerability.

The underlying cause of an earlier VirtualBox guest's kernel soft lockups remains
unresolved. The QEMU batch did not reproduce them; it does not prove a causal
repair or indefinite reliability. The verified source isolates signal delivery
after an earlier captured cleanup stall inside `os.killpg`, and retains explicit,
retryable cleanup failures. See [finalization notes](docs/FINALIZATION-STALL.md).

No publishing action is part of this draft. The owner must authorize the exact
publication revision and destination before any push, tag or GitHub release.
