# Catalogue source review (code only)

No source script was imported or executed. No snapshot, mapping artifact, policy
data, holdout, attestation or test evidence was opened during this review.

## Reusable selector evidence

`scripts/pull_clean_native.py` lines 28–37 define raw container CPU seconds,
memory bytes and disk byte counters with `container!=""` and
`container!="POD"`; network receive/transmit byte counters exclude loopback.
The same inventory defines resource request/limit gauges, pod identity and
pod→ReplicaSet→Deployment owner metric families, and 60-second aggregate Loki
volume/error rates with the fixed regex `(?i)error|fatal|panic|critical`.

`scripts/pull_baseline_supplement.py` line 27 defines 60-second workload readiness
via `min_over_time(kube_pod_status_ready{namespace="default",condition="true"}[1m])`.

These are candidates for a reviewed catalogue, not approvals to reuse the old
collection code. That code discovers settings and historical evidence and is not
the new runner's execution path. Container/network selectors need consolidation
into the runner's role inventory while preserving per-series metric identity.

## Evidence still missing for a real catalogue

`scripts/pull_clean_http_raw.py` reads native HTTP selector strings from an
external approved proposal; the selectors themselves are not literal source
constants in that script. Their actual metric/status labels, bucket units,
count/bucket source pairing and timestamps cannot be certified by this source
review. The operator must supply the already pinned sanitized proposal or a new
reviewed catalogue under separate permission.

The raw selectors above do not specify the new source-clock `source_metric`
label preservation, per-role owner UID selectors or independently identified
native metric-pipeline drop/refuse/export-failure queries. These require an
explicit source-bound writer/review step. Generic names and empty vectors must
not be converted into an actual healthy-zero catalogue.

## Estimate and status

Fixture reader/runner/CLI remains the drafted 6–10 focused hours of engineering,
including source review. A source-bound real catalogue still needs approximately
1–3 additional focused hours after the operator provides sanitized pinned
HTTP/pipeline selectors and labels; this is an estimate, not measured elapsed
time or a commitment to the 12 October smoke window. Missing evidence keeps the
real run blocked. The implemented fixture catalogue is explicitly synthetic and
cannot satisfy actual catalogue admission.
