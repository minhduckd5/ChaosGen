# Dose and model preparation — 25 October

This is the historical preparation record. Gate B was subsequently approved
and passed; see [actual results](lab-gate-b-results-20261025.md). Gates C/D
remain unapproved. The preparation statements below describe their original
checkpoint and do not authorize reusing the consumed Gate B episode.

Gate A is committed as `58679b5`. This preparation does not approve Gate B, C
or D. No application service has received a fault.

The owner's “now” answer set a planning anchor of **25 October 10:03 (+07)**.
That time is not an actual fault onset. Refresh the matching-window selection
if the counted session starts at another time; session 2 is unscheduled.

## Data and frozen recipe

The saved aggregate export selected learning on **21 October 10:03–11:47**:
7 minutes warm-up, 30 minutes fit, 7 minutes purge, 60 minutes calibration.
The separate **22 October 10:03–12:10** recording is reserved for healthy
evaluation and has not been scored. Selection used the existing health and
operational metadata rule, never detector scores.

The owner approved one additional aggregate-only Pod resource fetch for that
104-minute learning window: 20 resource series and 20 source-clock series,
105 samples each, **4,200 points**. No evaluation window, logs or traces were
fetched. Its local SHA256 is
`8383bfc3cc0dac3c98edafd1b4a587eb3412731973beb2d0320ed02a9fee24bf`.

The local bundle is `models/lab-pod-resource-session-20261025T1003`, manifest
SHA256 `4d815bbad5e41bf026bff0840857d187f3df1ea59b9975e188d87b0bae5680ba`.
It has 120 fit rows and 240 calibration rows across four services. The saved
and reloaded calibration scores match exactly. Extracting the physical-data
preparation into a shared function also preserves every fit/calibration value
against the committed implementation; see the parity evidence.

The bundle remains local; no promotion or adaptive routing is enabled.
The fixed evaluation recipe and UTC label schema are saved separately and must
be committed before a fault. Actual onset/removal timestamps can only be
recorded during the trial, not pre-filled in a schedule.

## Dose admission

All eight service/profile pairs pass the declared fit-only numerical rule for
both CPU and memory. This is admission for the reviewed history, not a promise
that a detector will catch the fault or that current target metadata is valid.
The exact capacity-input bytes used for admission are retained at
`docs/evidence/lab-dose-preparation-20261025/capacity-input-exact-bytes.json`
(SHA256 `2c9fa46f131413ffe5f9b61706bb79629bd9d57b3988a011baba379b01ef9a90`).
This copy preserves provenance across Git line-ending conversions; it is not
a fresh capacity observation.

| Service | Full CPU | Low CPU | Full memory cap / touched payload | Low cap / payload |
| --- | --- | --- | --- | --- |
| recommendationservice | 0.05 core | 0.01 core | 45 / 41 MiB | 22.5 / 18.5 MiB |
| paymentservice | 0.05 core | 0.01 core | 12.8 / 8.8 MiB | 6.4 / 2.4 MiB |
| productcatalogservice | 0.05 core | 0.01 core | 12.8 / 8.8 MiB | 6.4 / 2.4 MiB |
| shippingservice | 0.05 core | 0.01 core | 12.8 / 8.8 MiB | 6.4 / 2.4 MiB |

The memory cap includes a 4 MiB runtime reserve. Admission compares normal
memory variation with the touched payload, and checks headroom using the whole
cap. CPU and memory doses exceed twice the fit p95–p05 spread and the smallest
observed positive fit change. That last quantity is an empirical resolution
proxy, not a calibrated measurement of instrument precision. Flat or missing
support is explicit, never silently filled. Calibration and evaluation values
cannot influence admission. No dose is raised after a detector miss.

## Changed helper and rehearsal boundary

The Gate A helper hardcoded the full dose. Its request capacity fields verify
the real cgroup limits, so lowering those fields would misstate the target and
is refused. A helper change is necessary: `dose=full|low`, defaulting to the
unchanged full-dose arithmetic. Low CPU is 5% of actual CPU limit and low
memory cap is 5% of actual memory limit. Target ownership, PID/start-time
verification, global lock, expiry and owner stop remain required.

New helper SHA256:
`b464e799e235b60953fa52adbb4829ae923a96f6ae0b613eb4876cb85bd14e94`.
Old Gate A SHA256:
`01bdfea5de2d6cbac1b7df620707569954ed75ed5b52daad6b5622ab6cb281dd`.
The old proof does not count as proof of the new bytes.

Before first light: preview the existing uninstall and installer, require
healthy app/idle original lock/clear workers, archive old active state without
deleting prior audit records, install the new pin, and rehearse **CPU expiry,
memory expiry and owner stop for full and low on both workers** (12 cases).
Only the four pinned scratch Pods are created; real services are excluded.
The recorded main PID/start time is reused for verification. Verify kernel
caps, UTC versus monotonic timing, repeat cleanup, sentinel identity and app
health, then remove scratch Pods with UID preconditions. Preserve the lock and
audit records. A safety failure stops the sequence.

The existing front-end p95/error query uses 120 seconds because the scrape
interval is 30 seconds. It is chiefly a between-episodes gate. Immediate
readiness/restart/OOM observations, capped load, local expiry, heartbeat lease
and independent owner stop protect an active episode; the percentile query
cannot promise to observe a 30-second slowdown in time.

Gate B is one separately approved, **uncounted 30-second low-CPU shippingservice
trial**. Its default command only previews local pins. It must not execute
until the owner says GO for Gate B. No counted sessions start automatically.
