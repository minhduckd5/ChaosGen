# Recent calm support — CPU/memory study,23October2026

Current scope:16 attempts, four services, two workers, two eight-attempt sessions.
Network delay is deferred. This report supersedes the old earliest17/18October
window choice; the earlier report/evidence remains history. No model scoring,
fitting, live queries or fault execution occurred.

## Provisional anchor and recency rule

Owner suggested "now"; the current local minute was23October15:14+07. This is a
selection anchor only. No live run starts now: expiry/stop is not implemented or
rehearsed. Select again against the actual approved session start when ready.

Rule: latest qualifying evaluation at the planned local hour/minute on a prior
day, then latest learning support at that same hour/minute on an earlier day.
Both within seven days of session start, fully inside the approved export and
after17October00:00+07. No model scores, clock-time widening or older fallback.
Use one frozen model set across both sessions, same start hour within48h if
possible, with the pre-session drift check. Timing changes need review.

## Selected support (+07)

| Portion | Start | End |
| --- | --- | --- |
|learning|2026-10-21T15:14:00+07:00|2026-10-21T16:58:00+07:00|
|healthy_evaluation|2026-10-22T15:14:00+07:00|2026-10-22T17:21:00+07:00|
|learning warmup|2026-10-21T15:14:00+07:00|2026-10-21T15:21:00+07:00|
|learning fit|2026-10-21T15:21:00+07:00|2026-10-21T15:51:00+07:00|
|learning purge|2026-10-21T15:51:00+07:00|2026-10-21T15:58:00+07:00|
|learning calibration|2026-10-21T15:58:00+07:00|2026-10-21T16:58:00+07:00|

The saved export ends23October09:42, so it cannot supply an afternoon evaluation
for23October. The selected22October afternoon portion is the most recent fully
observed match. If the actual sessions move more than a few days, this old export
may no longer satisfy recency and a newer permitted export/collection is needed.
These are disjoint portions of one stored acquisition, not independent captures.
Source/workload provenance and lab feature mapping still need acceptance.

## Newly selected fit-only dose sanity check

| Service | CPU dose / p95-p05 spread | Memory dose / spread | Numeric visibility and headroom |
| --- | ---: | ---: | --- |
|recommendationservice|26.3x|1920.0x|pass numerical checks only|
|paymentservice|160.0x|41.0x|pass numerical checks only|
|productcatalogservice|37.0x|14.3x|pass numerical checks only|
|shippingservice|175.9x|131.1x|pass numerical checks only|

Proposed doses remain0.05 core and10% of the memory limit, checked per service.
These large dose/spread ratios mean conspicuous test faults under nearly idle
synthetic traffic. They do not establish detection of small faults, changing
production workloads, or performance under saturation. Flat observed memory
spread is not proof of infinite sensitivity or zero noise. Resolution, overhead
and actual actuator cap enforcement remain unverified. No dose was increased.

## Simplified safety and time

No netem, CAP_NET_ADMIN, qdisc changes or namespace cleanup in this study. Keep
exact owned process cleanup, independent node-local120s expiry/short heartbeat
lease, owner stop, global one-active-fault rule and isolated crash/partition tests.
Native worker timeout alone is insufficient. No helper has been installed.

Estimated stop work:8–12h (2–3h backend validation,3–5h helper/watchdog/stop,
3–4h rehearsal/fixes), saving4–8h compared with the earlier12–20h estimate.
Add4–8h collector/contract/model export and3–6h multi-service binding/tests:
15–26h total estimated engineering. These are not measured delivery promises.
Each fault session is162 minutes;324 total =5h24m. With30min drift check and
30–60min setup per session, allow7h24m–8h24m operator time plus recovery delays.

[Revised protocol](lab-calm-recency-protocol-20261023.md),
[run sheet](lab-second-system-run-sheet-20261023.md),
[numeric evidence](evidence/lab-calm-recent-review-20261023.json).
