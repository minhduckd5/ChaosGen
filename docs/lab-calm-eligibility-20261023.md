# Scope B calm-data eligibility and dose review —23October2026

Offline review of the approved saved seven-day numeric export. No live queries,
raw logs/traces, model scoring, fitting or TrainTicket replay. Data before
17October00:00+07 is excluded from eligibility calculations. The protocol was
recorded before interval selection; all referenced numeric-file hashes verified.

## Result

The export has enough observed-rule support to avoid a new four-hour calm
collection, conditional on accepting the lab source/workload provenance and
feature mapping. These are candidate portions, not a healthy-source certification.
They belong to one stored acquisition on different days, not independent captures.

| Portion | Time (+07) | Purpose |
| --- | --- | --- |
| Learning support |17Oct00:00–01:44|7min warm-up,30min fit,7min purge,60min calibration|
| Actual fitting |17Oct00:07–00:37|Fit three local detectors; dose check input only|
| Calibration |17Oct00:44–01:44|Fixed2% cutoff calibration only|
| Healthy evaluation support |18Oct00:00–02:07|7min warm-up,120min evaluation|
| Actual healthy evaluation |18Oct00:07–02:07|Reserved for later false-alert/coincidence scoring|

Selection was chronological, never by detector results. No estimator was run.
Frontend raw SLIs were inspected for eligibility; this does not mean reserved
detector outcomes were examined. Current-day drift checks remain mandatory.

## All sufficiently long observed-rule stretches

Intervals describe fully supported60-second bins, using (+07) local time.

| Start | End | Minutes |104min learning|127min evaluation|
| --- | --- | ---: | --- | --- |
|2026-10-17T00:00:00+07:00|2026-10-17T13:39:00+07:00|819|yes|yes|
|2026-10-17T13:40:00+07:00|2026-10-18T03:34:00+07:00|834|yes|yes|
|2026-10-18T03:35:00+07:00|2026-10-20T02:14:00+07:00|2799|yes|yes|
|2026-10-20T02:15:00+07:00|2026-10-20T23:44:00+07:00|1289|yes|yes|
|2026-10-20T23:50:00+07:00|2026-10-23T09:42:00+07:00|3472|yes|yes|

9,213 eligible minute bins. Nine rejected bins by first reason:
- Frontend5xx fraction>=1%:2.
- Frontend p95>=1s:1.
- Restart/operational change:1.
- Source-clock staleness:5.

Reasons are first-failure counts, not an exhaustive incident count. Source clock
age bound is90s at both endpoints; missing/reset/invalid buckets or clock reuse
cannot establish a healthy bin. Events shorter than the snapshot grid may be missed.

## Selected-portion SLI checks

| Portion | Maximum p95 | Maximum5xx fraction | Request-rate range |
| --- | ---: | ---: | ---: |
|learning|35.00ms|0.565%|2.367–3.483/s|
|healthy_evaluation|51.67ms|0.617%|2.500–3.517/s|

P95 is reconstructed from60s counter/bucket differences, not a claim of exact
Prometheus rate extrapolation. HTTP5xx defines the existing frontend error rule.
Request rate varies within the shown range; no perfectly constant-load claim.

## Per-service dose checks: only the30-minute fit portion

| Service | CPU p95-p05 (cores) | Proposed CPU | Memory p95-p05 | Proposed memory | Variation/headroom checks |
| --- | ---: | ---: | ---: | ---: | --- |
|recommendationservice|0.002011|0.05core|0.0100MiB|45.00MiB|pass numerical check only|
|paymentservice|0.000279|0.05core|0.3740MiB|12.80MiB|pass numerical check only|
|productcatalogservice|0.001348|0.05core|2.3820MiB|12.80MiB|pass numerical check only|
|shippingservice|0.000208|0.05core|0.0707MiB|12.80MiB|pass numerical check only|

CPU/memory doses exceed twice their observed spread and meet the numerical
headroom checks on these30 samples. Measurement resolution, injector overhead,
actual quota/cap enforcement and fault-day drift remain unverified; these are
not actuation approval or guaranteed detector response. No dose was increased.

**Network dose remains unverified for all four targets:** this export contains
native frontend HTTP and checkout RPC latency, not per-target latency histograms
for the four proposed targets. Do not use frontend latency as a substitute.
Exact RPC-path telemetry and safe peer/port selectors must be established before
network-delay admission. Keep the24-attempt proposed schedule, report this gate
open, and do not silently replace delay with another fault or drop to16 attempts.

## Scope and next work

Scope B is24 attempts in two12-attempt sessions, eight attempts/fault type;
each service/type appears twice. Nominal observation8h04m; operator time roughly
10–11h with checks/setup, plus recovery delays. One fault globally at a time.
Next: accept lab feature/source mapping, resolve path-latency/delay admission,
implement immutable local model export and the node-local expiry/owner stop,
and rehearse in isolation. No live execution before explicit approval.

[JSON evidence](evidence/lab-calm-review-20261023.json),
[predeclared review protocol](lab-calm-review-protocol-20261023.md),
[scope B run sheet](lab-second-system-run-sheet-20261023.md).
