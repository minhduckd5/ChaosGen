# Offline source observer

Implemented entry point: `scripts/observe_lab_domain_source.py fixture`. There is
no live mode, credential discovery, HTTP client, Kubernetes CLI, SSH fallback,
LLM call, scheduler write, or fault injection in this implementation. The
transport interface and projectors are exercised with fabricated responses.
`live_adapters_implemented`, `live_proof`, `fit_certified`, and `scoring_allowed`
remain false in every result. This change does not close the runtime catalogue.

The entry point requires SHA256-bound registration, catalogue, read plan,
semantic review, fixture approval and response documents. BEFORE and AFTER use
separate output directories and approvals. AFTER additionally binds the hash of
the complete BEFORE result. The approval pins code closure and mirror roots.
Owner booleans in fixtures are synthetic and are not real signatures.

The planner emits only named Kubernetes GETs, exact equality selectors for
Prometheus/Loki series, Prometheus buildinfo and boolean flags, or the logical
`named-container-metadata/1` fixed operator reader. It cannot represent
`/status/config`, POST, query values/log contents, list/watch, exec or arbitrary
commands. A future operator transport must enforce its own deadline and raw byte
budget. Post-return budget checks cannot interrupt a hung callback; no hard live
timeout has been demonstrated.

Two sequential passes compare pinned projections. A pass permits at most 64
reads, 10 seconds per read, 120 seconds total, 1 MiB per projection and 8 MiB of
projections. Failures retain a sanitized failure receipt and an immutable claim;
there is no automatic retry or resume. Do not remove the claim to obtain a better
observation. Acquisition is not a transaction across the backing systems.

Projectors discard annotations, environment variables and unapproved fields
before hashing. Flags retain only remote-write receiver, lifecycle and admin-api
booleans. Missing, unknown, partial, oversized or drifting metadata fails closed.
Kubernetes GET and flags responses can nevertheless expose unprojected data to
a reader. Live use remains blocked pending a separately reviewed source-side
projector/least-privilege transport and explicit real metadata authorization.

UID ownership is reconstructed from observed Pod/ReplicaSet/Deployment chains,
not copied from registration. Metadata owner slots must be registered as zero;
these reads do not establish historical matched slots. Native HTTP unsampled
status requires a separately pinned semantic review and matching observed VM
configuration digest. Neither a hash nor metric presence proves unsampled
telemetry, historical CLEAN, or zero end-to-end loss.

Verify the reviewed synthetic suite on this workstation:

```powershell
& 'H:/Project/AIO-Chaos-Tool/.venv/Scripts/python.exe' -I -S scripts/verify_lab_domain_synthetic.py
```

The script uses already installed dependencies, disables plugin autoload and
bytecode writes, redirects configuration/audit/temp output, and denies network,
process launches, sensitive paths and non-source reads outside its temporary
run directory. It is a Python audit boundary, not an OS sandbox. Existing replay
execution dependencies are imported only when historical replay is explicitly
run; this verification does not run that path or read historical artifacts.

Resilience hypothesis: a partition, stale approval or source change stops source
proof generation and subsequent capture admission without changing a backing
system. Synthetic cases cover refusal and preserve both mirror evidence paths.
No live recovery or fault cleanup timing is measured here.

Blast radius is new source files and isolated synthetic output. Local rollback is
to stop this CLI and retain the prior fixture exporter or revert the local
observer commit on this isolated branch. Preserve evidence and claim files.
There is no deployed resource or runtime data to roll back, and no measured
under-60-second rollback claim. The original checkout and freeze are unchanged.
