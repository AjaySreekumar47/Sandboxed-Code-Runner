# Sandboxed Code Runner

A Python CLI for an AI agent or operator to run one explicitly approved Python
script and CSV in a disposable Linux Docker container. The trusted supervisor
verifies a fixed policy, captures bounded output, enforces execution budgets and
reports whether cleanup was verified.

MIT licensed. Copyright (c) 2026 AJAY SREEKUMAR. See [LICENSE](LICENSE).

## Setup

Use Ubuntu Linux, Python 3.10+, Git and a local Linux Docker Engine/CLI with
cgroup v2. Keep the checkout on the Linux filesystem. Ubuntu on WSL 2 with Docker
Desktop integration is also supported; a conventional VM is a separate test
environment. No third-party Python packages are required.

```sh
sudo apt-get update
sudo apt-get install -y python3 git
git clone https://github.com/AjaySreekumar47/Sandboxed-Code-Runner.git
cd Sandboxed-Code-Runner
```

Install Docker using the [official Ubuntu instructions](https://docs.docker.com/engine/install/ubuntu/)
and configure access for your user using Docker's
[post-install instructions](https://docs.docker.com/engine/install/linux-postinstall/).
Docker access is a trusted host privilege. The runner requires default seccomp,
Docker's init helper and a daemon that can bind files from this checkout.
Rootless Docker additionally requires the systemd cgroup driver. Missing or
unobservable required controls cause preflight to fail closed.

Install the committed image **outside** a timed submission:

```sh
docker pull "$(cat image.lock)"
docker image inspect "$(cat image.lock)" --format '{{json .RepoDigests}}'
docker context show
docker version
python3 runner.py preflight
```

The fixed image is
`python@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14`.
The runner uses `--pull=never`; submitted files cannot select an image, mounts
or Docker options. Do not replace the lock with a mutable tag.

## CSV demo

From the checkout, run:

```sh
python3 runner.py run --script fixtures/count_categories.py --csv fixtures/orders.csv
```

The CLI exits 0 and emits one JSON result. Its relevant fields are:

```json
{
  "status": "completed",
  "exit_code": 0,
  "stdout": "{\"books\": 2, \"tools\": 1}\n",
  "stderr": "",
  "cleanup_ok": true
}
```

The complete result also includes timings, job metadata and inspection evidence.
Those fields vary. A script exiting 7 returns `process_error` and `exit_code: 7`;
the CLI exits 1. Diagnostics go to stderr. Submitted code executes in the
container; the supervisor itself runs on the trusted host.

## Architecture

```mermaid
flowchart LR
    A[Approved script and CSV] --> B[Validate regular files]
    B --> C[Trusted probe under fixed policy]
    C --> D[Stage inputs and journal ownership]
    D --> E[Create and inspect container]
    E --> F[Start, drain streams and inspect exit]
    F --> G[Remove and verify cleanup]
    G --> H[Structured JSON result]
```

`runner.py` owns the CLI, preflight and Docker policy. `supervisor.py` owns the
deadline, durable job journal, owner locks and recovery. `docker_transport.py`
drains stdout/stderr independently and bounds subprocess/pipe waits. The trusted
probe exercises the same container profile before each normal submission.

One post-preflight budget covers staging, create, inspection, start and execution:
30 seconds by default. The trusted operator may choose `--budget-seconds` greater
than zero and at most 30. Cleanup has a separate five-second grace. Each stream
retains its first 65,536 bytes while excess output continues to drain. The
`truncated` pair identifies which streams exceeded that cap.

## Isolation and limitations

The inspected container policy is fixed:

- Read-only root and input mounts; only a 16 MiB `/tmp` is writable.
- UID/GID 65534, all capabilities dropped, no-new-privileges and default seccomp.
- Network `none`, Docker's default per-container PID namespace and a private
  cgroup namespace; Docker init enabled and daemon log retention disabled.
- 0.5 CPU, 128 MiB memory, zero container swap and at most 64 tasks.

Containers share the guest/host Linux kernel. This is not a separate-kernel
security boundary or a guarantee against kernel vulnerabilities. The trusted
supervisor can access Docker; jobs receive no Docker socket or host credentials.
Only run the harnesses on a Docker backend you control. Acceptance results
demonstrate the listed controls on recorded environments, not universal safety
for arbitrary hostile workloads. See [lifecycle details](docs/LIFECYCLE.md).

Timeouts and interruptions remain visible even when cleanup also fails. Kernel
or VM unavailability can prevent any userspace deadline handler from running.
An earlier VirtualBox kernel stall's underlying cause remains unresolved; the
successful QEMU batch does not establish a causal repair. See
[finalization and stall notes](docs/FINALIZATION-STALL.md).

## Recovery

After an interrupted supervisor, preserve the JSON result and private evidence,
then run from the same checkout against the same backend:

```sh
python3 runner.py recover
```

Recovery verifies backend and job identity, staging sources, labels and image.
It skips active owners and removes only recorded, owned resources. Uncertain
create outcomes and failed cleanup remain retryable records; an empty Docker
listing alone does not prove an uncertain create is resolved. Do not delete
owner locks or use broad prune commands to bypass this protection. CLI success
requires completed work **and** verified cleanup. Archived history and stable
lock metadata are expected; unresolved records and staged jobs require review.

## Tests and release verification

```sh
python3 -m unittest discover -s tests -v
python3 acceptance.py
python3 phase2_acceptance.py
python3 phase3_acceptance.py
python3 phase3_acceptance.py
python3 phase4_acceptance.py
```

The local suite has 31 tests. The live suites require the installed image and
working Docker controls; they deliberately exercise limits and recovery.

For the full automated release gate, use **another fresh checkout** with no
prior state/evidence. Install prerequisites and the pinned image first, then:

```sh
python3 verify_release.py --candidate "$(git rev-parse HEAD)" --backend vm
```

It runs preflight, the demo, all local/live suites, benchmarks and cleanup/hash
checks. Use `--backend wsl` only for supplementary WSL verification. Generated
results are local; the tools perform no GitHub publishing. See the
[release procedure](docs/RELEASE.md).

## Benchmarks and verified results

The verified development source is
`88e0ac215915dadddcd1a1c5ff19d8dd0057b5e5` with the pinned image above. This public
publication history excludes private incident material. The file hashes in
[VERIFIED-SOURCE.json](VERIFIED-SOURCE.json) tie the unchanged runtime, fixtures,
tests and harnesses to that tested source; publication materials were added later.

Ubuntu 24.04.4 on QEMU 11.2.0/WHPX, 2 vCPUs and 2 GiB RAM, passed the CSV demo,
31 local tests, ten consecutive preflights, two complete Phase 3 suites and every
Phase 1/2/4 check. Cleanup and fixture integrity passed. A matching-source WSL 2
benchmark is recorded separately. Both benchmark batches passed all 68 invocations.

| Environment | Workload | Measured median, ms | Measured p95, ms |
|---|---|---:|---:|
| QEMU/WHPX VM | Print-and-exit | 1462.800 | 1742.957 |
| QEMU/WHPX VM | CSV counting | 1529.102 | 1735.054 |
| WSL 2 | Print-and-exit | 4128.113 | 4726.914 |
| WSL 2 | CSV counting | 4303.899 | 4696.826 |

Each workload has a separate first observation, three warmups and 30 measured
serial normal-CLI runs. Timings include preflight, supervision and cleanup. p95
uses sorted sample 29 of 30. There is no cold-cache claim. The environments
differ in resource allocation, kernel and Docker version, so these are separate
observations rather than a controlled backend-only comparison.

Recompute the committed public samples without Docker:

```sh
python3 benchmark.py --backend vm --prior-activity recompute --recompute benchmark-data/qemu-whpx
python3 benchmark.py --backend wsl --prior-activity recompute --recompute benchmark-data/wsl2
```

To collect a new batch on a clean committed checkout with the image installed:

```sh
python3 benchmark.py --backend vm --prior-activity 'Describe setup and workloads that ran before this batch'
```

Use `--backend wsl` on WSL. New private evidence goes to `evidence/`, and generated
benchmark data go to `release-data/`; both are ignored by Git. Do not publish raw
daemon inventories, kernel logs, journals, staging files or machine paths. See
[benchmark definitions and raw data](docs/BENCHMARKS.md), the
[verification summary](docs/VERIFICATION.md) and
[draft release notes](RELEASE-NOTES.md).
