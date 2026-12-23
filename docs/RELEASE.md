# Release preparation and reproduction

The proposed first public version is **v0.1.0-rc.1** for
`AjaySreekumar47/Sandboxed-Code-Runner`. Release notes remain a draft until the
owner explicitly authorizes publication. None of the project tools pushes,
tags, opens a PR or creates a GitHub release.

## Source provenance

The live-tested development revision is recorded in
[VERIFIED-SOURCE.json](../VERIFIED-SOURCE.json). The public history begins with a
separate publication root so private incident-specific material is not reachable.
The original development history remains preserved privately. Its revision is a
provenance identifier, not a commit available from this public history.

Runtime, trusted probe, fixtures, local tests, image lock and acceptance/benchmark
harnesses match the tested source byte for byte. Documentation, allowlisted
verification results and sanitized benchmark samples were prepared afterward.
The actual outgoing/public commit is the revision containing those materials;
record `git rev-parse HEAD` when reproducing it. Do not edit a commit to embed
its own hash into itself.

## Repeat the complete gate

Use a new Linux checkout with no prior `.runner-state`, `.runner-staging`,
`evidence` or generated `release-data` directory. Follow the [setup](../README.md#setup)
first and install the image outside timing. From the fresh checkout:

```sh
python3 verify_release.py --candidate "$(git rev-parse HEAD)" --backend vm
```

This verifies exact revision/clean tree, the demo, local tests, Phase 1–4 live
suites, benchmark samples, fixtures and final cleanup. Run an additional
`python3 phase3_acceptance.py` for the second complete Phase 3 repetition. The
recorded initial batch also required ten consecutive successful preflights,
each returning verified cleanup. Preserve failed attempts before retry/recovery.
WSL verification and benchmarks remain separate from the conventional VM gate.

For an offline source transfer, create a local bundle of the intended branch:

```sh
git bundle create candidate.bundle main
git bundle verify candidate.bundle
```

Clone it in another directory and check out the recorded exact revision. Do not
copy another checkout's runtime state, Docker configuration or private evidence.

## Public verification data

[VERIFICATION.json](../VERIFICATION.json) contains only an allowlisted summary.
The [benchmark datasets](BENCHMARKS.md) retain exact measured values and known
fixture output, plus validation/cleanup booleans. Job/container identifiers,
machine paths, raw inventories and absolute timing anchors were omitted.
Recompute statistics from `samples.jsonl`; report all failed/blocked attempts and
keep the separate first observations and warmups outside measured statistics.

Review the actual Git tree and every commit reachable from the intended push
ref, not just the current filesystem or `.gitignore`. Inspect every archive's
members and contents directly. Keep scan output, raw incident evidence, recovery
records, local Git configuration and transfer bundles outside the public tree.
Pattern scans supplement direct review and cannot prove the absence of every
possible secret. The private preparation handoff records the outgoing revision,
history decision and artifact checksums.

GitHub can generate its normal source archive from the authorized revision. A
separate sanitized verification/benchmark archive is useful as a compact dataset;
it is not a replacement for source or raw private diagnostic evidence.
