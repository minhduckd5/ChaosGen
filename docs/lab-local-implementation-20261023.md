# Lab local implementation status

Updated: 25 October 2026, Vietnam time. Branch: `feat/api-layer-explore`.

**Latest:** Gate B passed after explicit owner approval and clock repair. One
uncounted shippingservice low-CPU load expired normally after 30.015 seconds;
421 seconds of recovery passed, with clear workers and the original lock idle.
No model fitting/scoring, promotion or counted experiment ran. See
[actual Gate B results](lab-gate-b-results-20261025.md). Gates C/D remain
unapproved and need fresh session timing/readiness. The following preparation
checkpoint is historical; its clock blocker was resolved before first light.

**Current checkpoint:** Gate A is committed (`58679b5`). The fit-only dose
admission and fixed session bundle/recipe are committed (`2c2d033`). Low-dose
helper hash `b464e799e235b60953fa52adbb4829ae923a96f6ae0b613eb4876cb85bd14e94`
is installed and passed 12 changed-hash scratch checks across both workers.
Cleanup removed the four scratch Pods, confirmed both workers clear and kept
the original lock idle. No real-service fault, held-out scoring or promotion.

The current local-only bundle is `models/lab-pod-resource-session-20261025T1003`;
its manifest pin is
`4d815bbad5e41bf026bff0840857d187f3df1ea59b9975e188d87b0bae5680ba`.
Its calibration replay is exact. The full repository gate passed 2,247 tests
with five skipped and 75.90% coverage; all 424 Python pins still match.

The [Gate B run sheet](lab-gate-b-20261025.md) is prepared; its default preview
passed with networking/subprocesses denied. Live admission remains blocked by
the clock offset; no clocks were changed. Gates B/C/D remain unapproved.
The 10:03 planning anchor does not fix an actual counted-session time.

## Historical 24 October implementation record

Later24October update: all four actual workers/targets pass read-only
qualification using the current helper source. Automatic health/heartbeat wiring,
shared CAS lock and scratch-only namespace handling are implemented and tested
offline. Their actual-worker proof is pending Gate A. The status below describes
the earlier local-training slice; the current sequence, commands and latest
verification are in [the Gate A review pack](lab-gate-a-20261024.md).

## What is completed

The local implementation slice is complete: a named Pod-resource input contract,
explicit local training, immutable export/load/inference, capped CPU/memory node
helper, isolated Linux rehearsal and sixteen identity-only preflight files.
No helper has been installed in the lab and no live fault has run.

The three provisional detectors are fitted and saved together in
`models/lab-pod-resource-provisional-20261023T1514/`:

- Local pooled Isolation Forest.
- Pooled median/IQR rule.
- Per-service median/IQR rule with one pooled calibration cutoff.

The bundle uses the previously selected 21 October 15:14–16:58 learning support:
30 fitting and 60 calibration rows per service, 120 and 240 pooled. Seven physical
channels produce 28 rolling predictors. The IF has 256 trees; its effective
max-sample count is 120 because only 120 pooled fit rows exist. The 2% calibration
budget and strict score comparison are unchanged. Ties yield actual calibration
exceedances of 4/240 for IF, 4/240 for the pooled rule and 2/240 for the per-service
rule. Those are calibration figures, not false-alarm estimates.

Manifest SHA256:
`d07e043044207c8b8421dbe114bfa9709d149fe2554836d1b6e6e25e8ab50059`.
The artifact is 559,040 bytes. The loader checks this externally pinned manifest,
artifact bytes, exact feature semantics, identity and runtime before loading.
The saved/reloaded calibration scores match exactly. Joblib remains trusted
executable serialization; do not load arbitrary uploaded bundles.

The training process denied network creation/connections. It used only approved
lab numeric learning data and ownership metadata, with a separately pinned narrow
Pod-resource learning supplement. It did not score or learn from the reserved
22 October healthy evaluation or any fault recordings. The original candidate,
TrainTicket freeze and Analyze defaults remain unchanged. This is one local
bundle, not evidence for shared-model transfer or routing.

The directory names identify the provisional 23 October 15:14 session anchor;
they do not schedule a session or establish that its data is appropriate for a
new session time. Reselect learning/evaluation support under the fixed recency
rule for the actual approved session. Never quietly replace this bundle.

## What the fault actually tests

Read-only kernel inspection found no safe child-controller delegation inside the
recommendationservice application container. Moving its processes or changing its
controllers was rejected. The proposed helper instead requires an already empty,
delegated Pod parent, with CPU/memory limits matching the declaration. It creates
one owned capped child there. Application processes, Pod specs and parent limits
are not modified. Unsupported delegation stops; there is no host/container fallback.

The input contract is explicitly Pod-root CPU/memory, including the helper, and
Pod network rates. Pod-root identifiers distinguish parent series from sandbox
and application children; they are never summed together. The hypothesis is
resource anomaly detection in a service's Pod. A capped sibling may not degrade
requests; this is not proof of an application malfunction or causal diagnosis.

CPU quota is 5,000 microseconds per 100,000: 0.05 core. The memory cap is 10% of
the declared limit, including helper overhead. Four MiB is reserved within that
cap, leaving about 41 MiB touched payload for recommendationservice and 8.8 MiB
for each other target. Repeat fit-only dose admission using these Pod signals and
payloads before arming. Do not report the cap as measured consumption.

## Verification

Full synthetic gate: **2,146 passed, five skipped, zero failures/errors, 75.89697%
coverage**. All 416 final Python source hashes match the gate receipt. The five
skips cover excluded real/service integration, absent Helm, Windows permissions
and other explicitly unavailable integrations; they do not prove live readiness.
A separate 25-test focused run has no assertion failures, but is not a whole-repo
coverage gate. Both offline schedule and calm-review self-checks pass.

Seven isolated local Linux cgroup cases passed:

| Case | Observed removal |
| --- | --- |
| Short CPU expiry | 3.043 seconds from preparation |
| Short memory expiry | 3.043 seconds from preparation |
| Owner stop | 0.051 seconds after trigger |
| Killed supervisor | 0.113 seconds after trigger |
| Killed watchdog | 0.182 seconds after trigger |
| Lost heartbeat | 15.071 seconds from preparation |
| Full CPU duration with heartbeats | 120.107 seconds from preparation |

Kernel CPU quota was verified for each case. The short memory case peaked at
9,437,184 bytes, below its 12.8 MiB cap. Exact owned cgroups were removed, repeated
cleanup preserved the original receipt, stopped heartbeats were rejected, and the
synthetic application plus unrelated sentinel survived. These are local WSL/Linux
measurements, not actual worker, reboot, OS-hang or frontend-recovery evidence.

## What still blocks a live session

1. **Real worker qualification:** verify the existing Pod parent delegation,
   actual caps, app PID/start identity and headroom on both nodes. The
   identity-only files contain the read-only Kubernetes snapshot from 23 October;
   revalidate Pod/container identity before using them. No process IDs are guessed.
2. **Complete control path:** wire fresh frontend latency, errors, traffic,
   readiness and target identity into the heartbeat/stop decision. A manually
   renewed heartbeat is not an automated health check. The helper implements a
   per-node lock; it does not implement a distributed lock across both workers.
   The serial owner workflow must prove that a second node cannot start a fault
   before the first is reconciled.
3. **Operator access and rehearsal:** establish and rehearse the independent
   owner console/SSH stop route, deploy only the reviewed helper, and verify
   cleanup/readback on the actual nodes under separate approval. Local synthetic
   passes do not authorize installation, stress or a live rehearsal.
4. **Actual session admission:** select recent clock-matched data, check the
   declared Pod-level doses and source resolution, freeze the accepted bundle,
   complete the pre-session calm check and approve the exact session commands.

Do not represent the full experiment as ready. No fault execution, model
promotion, held-out performance claim or frozen TrainTicket rerun was performed.
No new dependency or hosting resource was added; work remains local and unpushed.

## Evidence and files

- [Human run sheet](lab-second-system-run-sheet-20261023.md).
- [Feature/training declaration](lab-local-training-contract-20261023.md).
- [Full gate receipt](evidence/lab-local-verification-20261024.json).
- [Training/export receipt](evidence/lab-local-training-20261024.json).
- [Isolated rehearsal receipt](evidence/lab-resource-guard-isolated-20261023.json).
- [Sixteen identity-only preflight declarations](evidence/lab-resource-preflight-20261023/manifest.json).

The current node helper exposes `preflight`, `run`, `watch`, `heartbeat`, `stop`
and `status`. Only `preflight --identity` resolves the declared app process and
checks existing node state without starting a fault. Other actions are for the
owner-approved node installation/session, not a desktop inference fallback.
