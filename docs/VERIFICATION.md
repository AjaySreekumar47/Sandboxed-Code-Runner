# Sanitized verification summary

Verified development source: `88e0ac215915dadddcd1a1c5ff19d8dd0057b5e5`.
Pinned image: `python@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14`.

The live verification ran in two fresh conventional Ubuntu Server 24.04.4
amd64 checkouts on QEMU 11.2.0/WHPX, with 2 vCPUs, 2048 MiB allocated RAM and a
40 GiB virtual disk. The guest exposed 2,063,187,968 bytes of memory. It used
kernel `6.8.0-163-generic`, Python 3.12.3, Docker Engine 29.10.2, containerd 2.4.3,
and cgroup v2 with the systemd driver. Default seccomp and AppArmor were active.
The smaller RAM allocation reflected available host capacity. No software
emulation or Windows security-setting change was used.

| Check | Result |
|---|---|
| Trusted preflight and exact CSV demo | PASS |
| Local tests | 31/31 PASS, repeated in both fresh checkouts |
| Ten consecutive additional preflights | 10/10 PASS; cleanup verified each time |
| Phase 1: P1-01 through P1-06 | All PASS |
| Phase 2: P2-01 through P2-04 | All PASS |
| Phase 3: P3-01 through P3-03 | All PASS in two complete suites |
| Phase 4: P4-01 through P4-03 | All PASS |
| Candidate fresh-checkout release verifier | PASS |
| QEMU VM benchmark | 68/68 PASS |
| Matching-source supplementary WSL benchmark | 68/68 PASS |
| Fixture integrity and final cleanup | PASS |

Both new VM checkouts stayed clean. Final independent checks found zero job or
control containers, zero Phase 2/3/4 control networks, zero staging paths and
zero unresolved records in those checkouts. Every tracked fixture matched its
candidate Git object. Stable lock metadata, traces and archived histories were
expected private evidence, not running workloads. No verification retry was
needed in the QEMU batch.

The guest log had no detected kernel lockups, RCU stalls, hung tasks or failed
system services. Two intentional memory-limit probes produced cgroup OOM kills.
This finite batch does not establish indefinite reliability. The underlying
cause of the earlier VirtualBox kernel stalls remains unresolved; the QEMU pass
does not prove a causal repair. See [finalization notes](FINALIZATION-STALL.md).

The matching WSL 2.5.10.0 baseline used Ubuntu/Python 3.12.3, kernel
`6.6.87.2-microsoft-standard-WSL2`, Docker Desktop 4.43.2 / Engine 28.3.2,
cgroup v2/cgroupfs, 12 reported CPUs and 8,140,308,480 bytes of memory. It ran
after the new QEMU guest was shut down. Its source and fixtures stayed clean;
no job/control containers, control networks, staging paths or unresolved records
remained in the baseline checkout. It is supplementary benchmark evidence,
not a second full WSL live-regression release gate. Older WSL results from
other commits were not reused or relabeled.

[VERIFICATION.json](../VERIFICATION.json) provides the machine-readable public
summary. [VERIFIED-SOURCE.json](../VERIFIED-SOURCE.json) lists the hashes and sizes
of the unchanged runtime, probe, fixture, test and harness files. The public
publication history was created separately to exclude private incident material;
the development revision above is a provenance identifier, not an ancestor in
that public history. Publication documentation/data were added afterward.

The [benchmark report](BENCHMARKS.md) includes numeric reproduction and raw
allowlisted samples. No private daemon/kernel logs, recovery records, host keys,
machine paths or raw inventories are included. Full diagnostics and original
history remain private. Repeat commands are in the [README](../README.md#tests-and-release-verification).
