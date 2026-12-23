# Lifecycle and measurement notes

Inputs are explicitly approved regular files, opened once and copied into private
per-job staging. A runner-owned probe runs under the same image/policy before any
submission. Docker create is inspected before launch, then its exact ID drives
status and removal. The backend and job label/path are durably journaled before
create; the owner lock lasts through finalization. Recovery never acts on a job
whose owner lock is held and never follows a foreign staging path.

The resource profile is fixed: 0.5 CPU, 128 MiB, zero container swap, 64 tasks,
read-only root and input mounts, 16 MiB /tmp, non-root UID/GID, no capabilities,
no-new-privileges, default seccomp, network none, private cgroup namespace and the
default per-container PID namespace. All cgroup observations in fixtures are reads.
The trusted host supervisor has Docker access; payloads cannot access the socket.

Post-preflight submission budget defaults to 30 seconds and includes preparation,
create, inspect, start and execution. Cleanup has a separate five-second grace.
Timeout/interruption stay the workload outcome even if finalization adds errors.
The CLI reports success only for completed work plus verified cleanup. Captured
stdout/stderr are separate 65,536-byte prefixes, with excess bytes still drained.
Daemon log retention is disabled. Cleanup uncertainty is visible and retryable.

## Benchmark boundaries

The only instrumentation payload is a fixed flushed stderr line at the beginning
of each benchmark-only script. The ordinary stream drain timestamps the first
observed complete marker, preserving it in captured stderr. It never executes a
host callback or grants payloads new policy controls. A second host timestamp is
recorded after the supervisor inspects the workload's exited state. Startup and
execution are therefore observed measurements, including attach scheduling and
inspection latency, rather than intrinsic in-container process durations.

End-to-end spans the harness's CLI spawn through exit/result collection. Startup
spans the post-preflight submission-preparation anchor through observed marker.
Execution spans marker observation through exited-state observation. Cleanup spans
entry into finalization through successful container-label and staging-absence
verification. Preflight is separately bracketed on the host. Validation before
preflight, journal archiving, result serialization/IPC and process shutdown are
outside these named sub-stages but inside end-to-end. Independent post-sample
cleanup checks and raw evidence writes occur between invocations and are outside
end-to-end. The sub-stage sum need not equal end-to-end.

No image pull/setup is timed. The first benchmark invocation is separately recorded;
metadata explicitly lists prior workloads and no cold-cache claim is made. Three
warmups are executed through the same CLI and validated, but have no reported
metrics. Thirty serial measured samples produce medians and nearest-rank p95; with
30 samples the latter selects sorted value 29. Every failed attempt is retained,
and a batch with fewer than 30 valid measurements cannot pass. Reruns get new IDs.

Readiness/exit/removal timing fields are additive result evidence. All ordinary
entry points and existing fields retain their semantics. Failure injection remains
owned by acceptance harnesses, never available as a submission option.
