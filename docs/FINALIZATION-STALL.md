# Finalization and the earlier VM stall

An earlier VirtualBox Ubuntu guest exhibited multi-minute CPU soft lockups,
service-watchdog failures and guest-wide responsiveness outages. The underlying
kernel/hypervisor cause remains **unresolved**. Reducing that VM's vCPU count did
not eliminate the observed problem. The later QEMU/WHPX verification batch passed
without reproducing those stalls; this does not prove that switching backends
repairs their cause or establishes indefinite reliability.

The earlier investigation also captured a supervisor waiting inside `os.killpg`
while terminating a timed-out Docker cleanup call. Bounding reaping alone was
insufficient because signal delivery itself could stall in the guest kernel.
The verified source retains these protections:

- Independent nonblocking stdout/stderr drains cover subprocess and pipe lifetime.
- A separate signal-delivery process closes inherited streams and locks before
  signaling. The supervisor uses nonblocking reaping during a bounded window.
- Matching live CLI/reaper identities keep cleanup unverified and the journal
  retryable. Recovery never signals a saved PID without an active invocation.
- Registry-lock acquisition is bounded, and durable history is committed before
  removing a pending record. Job traces bracket finalization operations.
- Phase 3 retains partial output and matching recovery metadata for a stalled
  invocation instead of silently treating unknown cleanup as clean.

The local regression suite covers blocked signal delivery, inherited lock
release, pending-termination recovery, inherited pipes, registry contention,
history-commit failure and timeout evidence retention. Every test passed in the
recorded verification. See [verification results](VERIFICATION.md).

These are userspace bounds while the kernel can schedule the supervisor. Ordinary
process creation, filesystem operations and the whole guest can still stall.
A successful probe must finish verified cleanup; otherwise preflight fails and
retains recovery information. Never increase a timeout or clear a record merely
to turn incomplete cleanup into a pass.

For another incident, preserve the CLI result, private job trace/journal, staged
input hashes, process state, Docker metadata and kernel logs before retries or
explicit recovery. Those may contain private paths and inventories; keep them
outside public reports. Use the normal [recovery command](../README.md#recovery),
honor active-owner locks and avoid broad container/runtime pruning.
