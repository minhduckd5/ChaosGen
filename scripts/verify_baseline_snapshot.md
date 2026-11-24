# Verify a downloaded baseline

`verify_baseline_snapshot.py` runs entirely offline. Inputs are immutable snapshot and audit artifacts produced by `prepare_entity_corpus.py`. It neither modifies inputs nor starts training or cluster operations.

## Run the current checkpoint

From `H:\Project\AIO-Chaos-Tool` in PowerShell:

```powershell
python scripts\verify_baseline_snapshot.py `
  --manifest scratch\baseline-check-20261007\live-manifest-a3b01fb4ce1b1b355dc47feaf9bec3e202a79e9ac5662cbfa6c11f3d57e985f9.json `
  --audit scratch\baseline-check-20261007\live-audit-09e9bc135010cdc859aa652bd590e015d9e84571612a2a23541d931f14828124.json `
  --output scratch\baseline-check-20261007
```

Exit 0 means assessment completed, including UNKNOWN or CONTAMINATED results. Invalid evidence or arguments return exit 2. Inspect the report's hours and gates before using any data. Reports are deterministic and content addressed.

## Evidence and decision rules

1. Verify raw SHA256, source fingerprint/Connect binding, audit-to-manifest hash, immutable audit hash and baseline interval hash.
2. Partition the requested window at its frozen sampling cadence. Only whole intervals contained in provisional audit-accepted windows can become CLEAN.
3. Check frontend traffic, p95 latency, application errors, log volume and log errors. Missing, invalid, duplicated or absent samples remain UNKNOWN; no zero imputation.
4. Check every supplied frontend probe and workload readiness series. Failures and mutation windows exclude subsequent feature dependency horizon, using the same frozen boundary policy as the original corpus audit.
5. Apply an explicitly supplied, frozen operator-approved SLI policy. Without one, nonzero errors are unclassified rather than automatically treated as outages or expected business behavior.

States:

- **CLEAN:** complete evidence in the stated frontend/health scope, attestation coverage and SLI policy all pass.
- **UNKNOWN:** evidence or policy is absent, incomplete or invalid for certification.
- **CONTAMINATED:** a verified mutation/recovery window, health failure or approved SLI breach intersects the interval. Missing evidence may also be listed.

## Required historical series

The raw TelemetryDataset uses these `query_id` values:

| Signal | Query ID |
| --- | --- |
| Frontend traffic | `boutique_http_requests_rate5m` |
| Frontend p95 | `boutique_http_latency_p95` |
| Frontend error ratio | `boutique_http_error_ratio_rate5m` |
| Frontend log volume | `log_volume` |
| Frontend log errors | `log_error_rate` |
| Historical frontend probes | `baseline_frontend_probe_success` |
| Historical workload readiness | `baseline_workload_ready` |
| Historical available/desired deployment ratio | `baseline_deployment_available` |

Application series must identify `frontend` via `entity_name` or service/app labels. Every supplied probe/readiness series must have a valid sample equal to 1. Historical probe data must represent failures within each sampling interval (for example, a minimum over the interval), rather than just sparse instantaneous probes. Current health checks cannot substitute for historical samples.

The original guided snapshot has no historical health series under the last three IDs, and its log-error query failed. Supplemental evidence can supply them without modifying the original artifact or its audit.

## Pull supplementary evidence and rerun

`pull_baseline_supplement.py --manifest` accepts the original manifest, with `--output` pointing at an evidence directory. It uses the configured pinned endpoints, performs read-only source captures before/after, and pulls one-hour chunks at the frozen 60-second cadence. Successful responses are cached with request/response hashes. After three failed chunks in a query it stops that query, records gaps and continues. The bundle contains the original manifest hash, source proofs and provenance.

Pass the resulting `baseline-supplement-*.json` as `--supplement` to the verifier, together with the original manifest/audit. This merges health/log telemetry only. Original attestation/audit coverage and mutation gates remain unchanged. A zero log-error value is supplied only where the matching log-volume query has an actual series; absence of log coverage remains missing.

The completed 2026-10-07 pull fetched 168 chunks each for frontend probes, pod readiness, deployment availability and log errors (672 total; 0 failed). Its bundle is `scratch/baseline-check-20261007/baseline-supplement-db06a809ab61a7accfb98674214435dad8d983a899f396966712a65a5c7bdaef.json`. The verifier's three-state results still require SLI policy and original historical audit coverage.

## Frozen SLI policy

Supply `--policy-sha256` with the operator-approved exact-file hash recorded before execution. The verifier rejects absent/mismatched pins before policy-backed assessment. Legacy fixture policies accept rate/log-rate bounds; they are not the approved lab policy.

The approved `baseline-sli-policy/1` uses p95 ≤1 second, error ratio ≤1%, at least 200 frontend requests per trailing 5 minutes, no business exemptions, and log errors as corroboration. Its pinned native source is `http_server_request_duration_seconds_count/bucket` with the same frontend/namespace/cluster/job/instance labels for all SLIs. `pull_baseline_http.py` downloads immutable one-hour raw-counter-derived responses after verifying the policy pin and source/config identity. `--http-evidence` merges these count/ratio/p95 series together; no sampled spanmetrics fallback is allowed.

Missing numerator becomes zero only with the defined unsampled metric path, matching native source, scrape/liveness evidence, zero metric-point refusal/export failures and histogram +Inf/count agreement. Missing evidence remains UNKNOWN. Unclassified 4xx remain UNKNOWN. Positive Loki log-error with absent/zero ratio is UNKNOWN. Insufficient request count or completeness is UNKNOWN even if latency/ratio appears high; with sufficient complete evidence, an SLI breach is CONTAMINATED. Independent health/mutation failures still exclude affected intervals.

The approved exact-file hash and freeze timestamp are in `scratch/baseline-check-20261007/approved-policy-freeze-20261007.json`. Source discovery used a current sampling configuration inspection and historical series availability; thresholds were approved separately before native HTTP evidence collection/evaluation. No threshold was tuned after the result. The producer stores all raw values and response provenance, including zero-numerator inference flags.

This scope is frontend SLI and supplied workload health, not certification of every application's training features. The direct operator clarification on 2026-10-07 requires **48 cumulative CLEAN hours**, without continuity, and keeps 168 cumulative CLEAN hours for promotion. Schema `/3` records `baseline-window-gates/2026-10-07-cumulative-48h`. Historical `/1` and `/2` reports remain immutable and retain their original gate interpretations.

Each disconnected candidate CLEAN run needs its own feature lookback. Round the frozen dependency horizon up to whole sampling cadences, exclude that initial support, and require at least one full remaining cadence. For the current horizon 354s and cadence 60s this means 360s warmup and at least 420s raw support; no empirical hours-per-segment cutoff is introduced. Unsupported fragments become UNKNOWN. Never bridge gaps or count duplicated samples; future chronological splits must use the same CorpusBoundaryPolicy for purge/embargo, independently of the cumulative-hours gate.

Neither window field is full dataset eligibility or training authorization. `longest_clean_hours` is diagnostic only. Public dataset eligibility and other T4/T5 gates remain separate, and `training_authorized` is always false. Missing historical source/audit attestation cannot be reconstructed from telemetry alone. Reason durations can overlap and must not be added together.
