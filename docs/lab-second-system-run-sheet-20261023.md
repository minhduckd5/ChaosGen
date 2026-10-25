# Lab experiment: operator run sheet

Updated: **25 October 2026**. All times use **Vietnam time (+07)**.

**Gate B now passed:** the approved, uncounted shippingservice low-CPU trial
ran once for 30.015 seconds and completed 421 seconds of clean monitored
recovery. All 12 workloads remained ready at observations, with zero frontend
errors and maximum p95 28.33 ms. Cleanup and original idle lock verified.
Windows clock repair passed without peer/startup-type changes. No model
scoring or counted attempt ran. See [Gate B results](lab-gate-b-results-20261025.md).
**Next boundary: Gate C requires refreshed timing/readiness and owner approval;
Gate D also remains unapproved. Do not rerun the consumed Gate B episode.**

### Preparation checkpoint before Gate B (historical)

**Latest checkpoint:** Gate A is committed (`58679b5`); fit-only dose admission,
the new local bundle and fixed recipe are committed (`2c2d033`). Low-dose
support required helper changes. That new hash passed 12 additional scratch
cases (full/low CPU expiry, memory expiry and owner stop on both workers).
The one safely aborted SSH-timeout attempt is retained. All scratch Pods were
removed, both workers clear, original lock idle and app healthy at cleanup.
Repository gate: 2,247 passed, five skipped, 75.90% coverage; 424 source hashes
still match. No real-service fault or held-out scoring has run.

**Next:** use the [human Gate B run sheet](lab-gate-b-20261025.md). Its preview
passed offline; live admission is blocked by the laptop/worker clock mismatch.
No clock settings were changed. Gate B/C/D still need separate approval;
counted-session timing must be refreshed from the old planning anchor.

### Historical 24 October Gate A record

**Continuation policy approved by the owner:** scratch checker/scaffolding
failures may be fixed offline and that worker's full seven-case rehearsal
restarted without another approval, after proving timely removal, no real-service
effect, clear workers, a consistent lock and healthy application. Keep every
failed attempt. Stop and ask for an overdue load, real-service effect, uncertain
cleanup, inconsistent lock, uncleared worker or failed application health check.
Earlier instructions to stop for every harness defect are superseded by this rule.

The shared controller now has an explicit post-removal read-only check of the
PID/start identity recorded before actuation. This applies to both scratch and
future real-session paths; it never rediscovers a process after the drill.
Installed helper/resolver bytes are unchanged. Focused checks pass; full regression
and the actual-worker rehearsal now pass:2,206 repository tests, five skipped,
75.90% coverage; seven fresh drills on each worker, plus verified uninstall/reinstall.

**Current Gate A status: PASS for the approved scope.** Both workers passed all
seven drills in fresh complete sequences. Scratch targets explicitly use the
recorded container PID1/start identity through the helper's existing request API;
real-target strict resolution is unchanged. A safe staging failure was repaired
offline and worker1 restarted from the beginning. Failed attempts remain recorded.
No application service received a fault. See the
[measured results and limits](lab-gate-a-drill-results-20261024.md).

All four scratch Pods were removed with UID preconditions. Both workers have
empty active inventories and application health passes. The helpers were
uninstalled and independently verified absent, then reinstalled at the same
approved hash with fresh empty state. Private audit archives, namespace and idle
lock remain. Reuse that lock; never reset it or blindly recreate the initial
whole manifest. Gates B/C/D remain unapproved.

The frontend window is4 x the actual scrape interval:4 x30s=120s. Treat it as an
**admission/between-episodes gate**, and a slow backstop during an episode; it
does not guarantee detection within30s or60s of a problem starting. Faster episode
checks use Kubernetes target readiness, restarts and current OOM state, node-local
PID/headroom checks,15s heartbeat loss and hard120s expiry. Query/API delay applies.
A sustained frontend violation can still cross its threshold before120s; it is
not correct to say the monitor can never react during a fault. Removal remains
<=30s after a recognized stop trigger;>=60s fails acceptance.

Uninstall preview, real removal, independent absence verification and pinned
reinstall all passed on both workers. Archives retain20 started scratch episodes
across all continuations;14 belong to the successful final sequences. This is
not real-service validation or approval for the next gates.

## 1. What we are trying to find out

Can an Isolation Forest trained on this lab's normal activity detect CPU and
memory problems better than two simple statistical rules, without raising too
many false alarms?

We will train on normal recordings, freeze the models, and then test them using
faults with known targets and start times. Fault recordings are **test data**;
they must never be used to train the models or change their alert cutoffs.

This is a second application after TrainTicket. It will not answer whether one
shared model works across different systems. TrainTicket's results stay frozen.

## 2. What we will test

| Service | Machine | CPU limit | Memory limit |
| --- | --- | --- | --- |
| recommendationservice | worker1 —10.50.1.211 | 0.2 core | 450 MiB |
| productcatalogservice | worker2 —10.50.1.212 | 0.2 core | 128 MiB |
| paymentservice | worker1 —10.50.1.211 | 0.2 core | 128 MiB |
| shippingservice | worker2 —10.50.1.212 | 0.2 core | 128 MiB |

These placements and limits were checked on 23 October. Check them again before
running. If a service moves or its identity changes, stop and update the setup;
do not automatically target a different pod.

There are **two sessions**, with **eight faults in each**. Each session tests CPU
and memory once on every service. Across both sessions, that gives:

- **16 faults total:** eight CPU faults and eight memory faults.
- **Two attempts for each service/fault combination.** The latest dose proposal
  assigns one full and one low attempt, so they are not same-dose repetitions;
  its implementation/admission follows Gate A.
- **Only one fault active anywhere in the lab at a time.**

Each service has only one running replica, so a fault can affect user requests.
We will not inject into the control machine, frontend, checkout, currency, ad,
Redis, the load generator, DNS or the monitoring machine. Keep the normal load
and application configuration unchanged. Network delay is saved for later work.

## 3. What must be ready first

| Requirement | Current position |
| --- | --- |
| Find suitable normal recordings | Recent candidates found; reselect for the actual session time |
| Agree how lab metrics become model inputs | Named Pod-resource contract implemented; see training contract |
| Train and save the three models, their preprocessing and alert cutoffs | Saved provisional bundle; exact reload parity passed; session admission still pending |
| Enforce exact CPU/memory caps in the target Pod | Read-only qualification plus capped scratch drills passed on both workers; service first light pending |
| Fault removes itself if the controller disappears | Actual-worker controller-loss removal14.615s/14.584s; explicit lock recovery passed |
| Separate operator emergency-stop path | Separate-SSH owner stop passed both workers; console login owner-confirmed, interactive console stop untested |
| Test stopping and recovery in an isolated environment | Local Linux checks and seven actual-worker scratch drills each passed; uninstall/reinstall verified |
| Approve the final tested commands and live session | Gate A passed; B/C/D remain unapproved |

Read [the next-step sequence and Gate A scope](lab-gate-a-20261024.md).
The actual Pod parents passed read-only checks on both workers on24October.
Automatic health wiring, node expiry/stop and the shared CAS lock now have the
scoped Gate A proof. This does not substitute for session-specific readiness or first light.

**Do not begin service fault injection until every requirement above is satisfied.**
The operator keeps credentials outside this document and the repository.

## 4. Use recent normal data

We can reuse suitable stretches from the saved seven-day export instead of
collecting another four hours by default. Do not use anything before
**17 October 00:00** or reopen older reserved training/test data.

Choose windows using system health only, never detector scores:

- Frontend95th-percentile latency below **1 second**.
- Frontend server-error rate below **1%**, with real request traffic.
- No restart, rollout, readiness failure, changed resource limit or identity.
- No missing observations or stale source clocks.

The first window needs **104 minutes**:

| Part | Length | Purpose |
| --- | --- | --- |
| Warm-up | 7 minutes | Give rolling calculations enough earlier observations |
| Fitting | 30 minutes | Learn normal behavior and check proposed fault strengths |
| Separation | 7 minutes | Keep fitting history out of calibration |
| Calibration | 60 minutes | Set each detector's alert cutoff at the fixed2% setting |

A separate window needs **127 minutes**: seven minutes of warm-up and120 minutes
for measuring false alarms. Do not use this second window to tune anything.
These are separate portions of one saved capture, not independent recordings.

**Selection rule:** start from the planned first-session hour. Choose the most
recent complete evaluation window at that same local hour on a previous day,
then the most recent complete learning window at that hour on an earlier day.
Both must be within seven days before the session, after the cutoff, and must
not overlap or bridge gaps. Do not silently switch to older windows or a different
hour when a match is unavailable.

For the provisional **23 October 15:14** anchor, we found:

| Purpose | Candidate window |
| --- | --- |
| Learning support | 21 October 15:14–16:58 |
| Healthy evaluation support | 22 October 15:14–17:21 |

**These are provisional, not a booked session.** Select again when the actual
start is known. The saved export ends23 October 09:42, so a later experiment may
need a newer permitted export. The earlier17/18 October midnight pair is no
longer the proposed choice. If no recent suitable pair exists, collect new normal
data under a separate collection approval.

Keep the same saved models for both sessions. Aim for the same local start hour,
within 48 hours. Check for changes before each session; do not automatically
retrain if that check fails. Source provenance and the feature mapping still need
acceptance even when the numerical health checks pass.

## 5. Where the fault runs and how strong it will be

The application container cannot safely host a separately capped child process:
its required child controllers are not delegated. We will not move application
processes or change those controllers to force it. The proposed helper instead
runs in its own capped child of the same Pod, alongside the application container.
The model therefore uses **Pod-level CPU and memory**. This tests resource-signal
detection for the target service; it is not an application code fault, and a
capped sibling need not slow requests. Do not claim otherwise.

The real Pod parent must already delegate CPU, memory and process controllers,
be empty of direct processes, and have the declared limits. All four passed
the24October read-only check; recheck immediately before actuation. If either worker
fails that check, stop; do not change system cgroups or use host stress as fallback.

Each fault lasts **two minutes**. Its strength is fixed before testing:

| Fault | Proposed extra load |
| --- | --- |
| CPU, all four services | Up to0.05 CPU core —25% of the current0.2-core limit |
| Memory, recommendationservice | Up to45 MiB —10% of its limit |
| Memory, the other three services | Up to12.8 MiB each —10% of their limits, rounded down to whole bytes |

The memory cap includes the helper itself. Leave 4 MiB for its runtime, giving
a touched allocation of about 41 MiB for recommendationservice and 8.8 MiB for
each other service. Record measured total cgroup usage; do not report the cap as
the actual memory allocation.

Check each service using **only its 30-minute fitting portion**. The dose must
exceed twice the usual variation (the gap between the 5th and 95th
percentiles) and be larger than the measurement resolution. Peak normal
usage plus the bounded fault and its overhead must remain below 80% of the resource
limit. Verify that the injection tool actually enforces these caps; its CPU
percentage setting may mean something different from a container CPU quota.

The original numerical checks passed for the provisional windows. Local Linux
checks now exercise kernel caps and memory overhead; repeat the dose check against
the declared Pod metrics and actual bounded payload before arming a real worker. If a check
fails, stop for a revised decision. **Do not turn the fault up because a detector
misses it.** Rehearsal faults do not count as final test attempts.

These are large disturbances compared with this lightly loaded lab's normal
variation. Say that clearly in the thesis: detecting them does not prove that
small faults on a busy production system would be detected.

## 6. What the operator does in each session

**Before the timed experiment:** allow 30–60 minutes for setup, then 30 minutes
watching normal activity. Confirm the target identities, traffic, frontend health,
monitoring freshness and both stop mechanisms. A failed check pauses the study;
do not refit models or change cutoffs to make the check pass.

The table below starts at **00:00 on the experiment timer**, after those checks.
Repeat the same order in session2.

| Time after timer starts | Service | Fault |
| --- | --- | --- |
| 00:00–00:07 | All services | Verify seven uninterrupted calm minutes |
| 00:07 | recommendationservice | CPU |
| 00:27 | recommendationservice | Memory |
| 00:47 | productcatalogservice | CPU |
| 01:07 | productcatalogservice | Memory |
| 01:27 | paymentservice | CPU |
| 01:47 | paymentservice | Memory |
| 02:07 | shippingservice | CPU |
| 02:27 | shippingservice | Memory |
| 02:42 | All services | End only if the final follow-up and recovery checks are complete |

For each fault:

1. Confirm the previous seven minutes were calm and the target is still correct.
2. Start exactly that fault and record its actual start time.
3. Let it expire after two minutes; verify the extra load is gone.
4. Keep observing until at least15 minutes after its start. Record whether the
   injected service alerted within five minutes and within15 minutes.
5. Start the next fault no earlier than20 minutes after the previous start,
   and only after seven uninterrupted calm minutes. If recovery is slow, delay
   the schedule. Never shorten follow-up to catch up.

The calm check before the next fault may overlap the recovered part of the
previous follow-up. That follow-up is still not a new healthy training sample.
A two-minute fault does not guarantee detection while it is active: the fixed
confirmation rule needs two complete one-minute observations after fault onset.

Do not retry a fault whose start or cleanup is uncertain. Keep aborted and
unavailable attempts in the report; do not automatically replace them.

## 7. When to stop immediately

Stop the current fault and stop scheduling new ones if any of these happens:

- Frontend p95 reaches **1 second**, or its server-error rate reaches **1%**,
  measured over the configured complete 60-second window.
- The target restarts, runs out of memory, becomes unready, exceeds a cap or
  changes identity.
- An unexpected service or machine is affected.
- Monitoring is missing/stale, the control connection or heartbeat is lost,
  or the operator requests a stop.

Do not use detector scores to decide whether the experiment is safe.

**Stop and recovery procedure:**

1. Cancel all remaining scheduled starts.
2. Stop only the exact stress processes created for this attempt.
3. Independently verify that those processes and their extra load are gone.
4. Watch frontend, target and dependencies until there are seven clean minutes.
5. If cleanup is uncertain, end the session and investigate. Do not restart the
   app automatically, kill unrelated processes or retry blindly.

The stop mechanism must be demonstrated to remove the fault within 30 seconds
of an abort trigger. Removal taking 60 seconds or longer fails acceptance.
Normal expiry must remove it by its 120-second deadline plus at most five seconds.
Local Linux expiry and stop tests meet these timing requirements. This is not
yet evidence of the actual lab nodes, complete health monitor or app recovery.

## 8. What the report will show

Compare three detectors: the local Isolation Forest, a pooled statistical rule,
and a rule with a separate normal level for each service. Use one fixed model
set for both sessions. Keep the 2% calibration setting and require two consecutive
valid one-minute observations before confirming an alert. Never fit during analysis.

Report:

- How many faults the **injected service** detected within five and15 minutes,
  and how long confirmation took.
- False alarms and chance alerts during the separate healthy window.
- Alerts grouped at the same timestamp into incidents per hour, together with
  time/rows flagged so a persistent alarm does not look deceptively quiet.
- Missing data, aborted attempts and unavailable results, including reasons.

Use fault-type totals as the main comparison. Per-service figures are descriptive:
there are only two attempts per service/fault combination. Two sessions do not
make all attempts independent. Record order, session and workload effects.

Thesis limits: steady synthetic traffic, conspicuous doses, small samples,
control-node services excluded, one saved healthy capture, and a lab input
representation different from TrainTicket. Do not claim universal transfer,
root-cause diagnosis, production readiness or a causal comparison of workers.

## 9. Time and work still needed

| Item | Estimate |
| --- | --- |
| Fault observation, one session | 2 hours 42 minutes |
| Fault observation, both sessions | 5 hours 24 minutes |
| Operator time, both sessions with setup and calm checks | 7 hours 24 minutes–8 hours 24 minutes, plus recovery delays |
| Capped helper and isolated rehearsal | Local and both-worker Gate A checks passed |
| Resource model contract and immutable bundle export | Implemented; training status in implementation report |
| Actual worker qualification, health controller and independent stop | Gate A passed; requalify before real-service first light |

Dropping network delay saves an estimated4–8 engineering hours. That historical estimate is not a completion claim. Remaining work depends on
session-specific dose/model readiness; no reliable wall-clock promise is available yet. No new hosting purchase is
proposed. The main costs are engineering and operator time on the existing lab.

## Technical checklist for implementation

This section distinguishes implemented local tooling from required live gates. It is not a live command pack.

### Automatic expiry and independent stop

Use the SAME small node helper on both workers, not a new scheduling platform:

1. Owner runs serial episodes with one non-expiring global study lock. A node refuses to arm
   until exact target, owned-worker/rule state, cap and cleanup checks pass.
2. Node-local supervisor owns a non-extendable120s monotonic deadline and root-owned
   increasing-sequence heartbeats over pinned SSH, with a15s lease expiry.
   Controller cadence is about1s plus bounded RPC/query time. A client/API failure
   cannot extend the deadline. Messages bind the exact episode and sequence.
3. Arm a separate node-local cleanup watchdog BEFORE actuation. It owns the same
   deadline/state, polls at0.1s and survives loss of
   SSH, ChaosGen, the actuator and the supervisor. An unarmed watchdog denies start.
4. CPU/memory workers also have their own timeout; keep them inside the target
   accounting scope with exact owned process identities and enforced caps. A
   sibling host stress process would test the wrong scope. Never kill app workers.
5. There are no network rules to remove. Limit the helper to exact owned CPU/
   memory workers and fixed capped actions; no generic shell command execution
   or CAP_NET_ADMIN. The independent watchdog must survive supervisor death;
   do not rely only on its stop hook or a timeout in the SSH/client process.
6. Independent owner stop uses a separate terminal or worker console and the same
   idempotent cleanup path. Persist root-owned state/boot identity for reconciliation;
   no episode resumes after crash/reboot, no timeout retry, no deadline reset.

Existing process-local DMS, killing CTK and Kubernetes CR duration do not prove
remote expiry. Reuse them only as extra layers. The approved helper is installed
and Gate A has now tested the selected expiry/stop/lock paths on both workers.
No systemd unit was installed, no kernel-hang guarantee is made, and real-service
session admission remains separate.

Rehearse normal expiry, owner/SLI abort, lost connection/API, killed actuator,
killed supervisor, stale monitor, duplicate/replayed requests, partial arm,
PID/Pod changes, repeated cleanup and restart/reboot reconciliation on an isolated
synthetic target. Preserve unrelated sentinel processes to prove scope.
Required removal:<=30s after abort trigger,>=60s fails acceptance; normal expiry
by deadline + 5s. Measure, do not claim from source inspection. No software timer
can guarantee cleanup while the node kernel/OS is hung; no real-node reboot is
an authorized rehearsal. No automatic restart or destructive rollback.

### Fixed model settings and data handling

- Isolation Forest: 256 trees, max_samples=256, seed42, one worker.
- Alert comparison: strictly score>cutoff, with conservative handling of ties.
- Calibration target: at most2% of eligible healthy calibration rows above cutoff;
  this does not guarantee a 2% false-alarm rate on later data.
- Preserve valid zeros and extreme finite values. Missing or insufficient input
  stays UNKNOWN; it must not cause an inference-time fit or a legacy zero-fill fallback.
- Finalize a named lab feature contract rather than guessing how Eadro's opaque
  columns map to lab metrics. Save model, preprocessing, threshold, contract,
  runtime versions and source/input hashes before evaluation. Do not overwrite
  the old lab candidate or rerun TrainTicket to produce these files.
- Healthy-window coincidence uses the fixed seed 42 and 5,000-window method.
  Group incidents only when confirmation timestamps match exactly; report
  coverage, row exceedance and persistent alarms alongside incident starts.
- Polling every five seconds does not make a 60-second source five seconds fresh.
  Bind freshness checks to actual scrape and metric-window support.

### Optional offline checks

These commands only check/print the plan. They cannot collect, train or inject.
Run from the repository root with Python 3.10 or later:

```powershell
python -I -S scripts/prepare_lab_second_system.py --self-check
python -I -S scripts/prepare_lab_second_system.py
python -I -S scripts/review_lab_calm_export.py --self-test
```

### Supporting records

- [Recent calm-window findings](lab-calm-recent-eligibility-20261023.md).
- [Window-selection rule](lab-calm-recency-protocol-20261023.md).
- [Numeric evidence](evidence/lab-calm-recent-review-20261023.json).
- Approved saved export:
  `H:/Project/.web/microservices-demo-1/local/observability-fetch/exports/7d-20261023T024200Z-baseline-candidate-aggregates`.
- Recorded cluster context/namespace:`default` / `default`; API 10.50.1.210:6443;
  Prometheus 10.50.1.220:9090. Revalidate before use; never put credentials here.

**Current boundary:** Gate A passed, including14 fresh scratch drills and real
uninstall/verify/reinstall on both workers. Helpers are installed again with
empty active state; audit archives and the original idle lock remain. No
application service fault, counted experiment, model promotion or scoring ran.
Dose admission/low-dose support and session-specific model readiness come next;
B/C/D remain unapproved. Detailed limits are in the results report.

See [implementation status](lab-local-implementation-20261023.md) and
[the Pod-resource training contract](lab-local-training-contract-20261023.md).
