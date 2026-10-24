# Lab as a second application: proposed experiment

Current decision23October: **CPU/memory only,16 attempts in two8-attempt sessions**.
Network delay is future work. The [current run sheet](lab-second-system-run-sheet-20261023.md)
and [recency-based calm selection](lab-calm-recent-eligibility-20261023.md) supersede
all earlier60/24-attempt counts and the earliest17/18October window choice below.
The owner's "now" is a provisional15:14+07 selection anchor, not a live run:
node-local expiry/owner stop is still unimplemented and untested.

Latest decision23October: **scope B supersedes the60-attempt expansion below**.
The [current run sheet](lab-second-system-run-sheet-20261023.md) proposes24 attempts
in two12-attempt sessions, every service/type twice. Existing saved aggregate
support is reviewed first; fresh calm collection is conditional, not mandatory.
See [eligibility and fit-only dose findings](lab-calm-eligibility-20261023.md).
No live execution is approved. Earlier counts/targets/times below are history.

Update23October: the [preparation run sheet](lab-second-system-run-sheet-20261023.md)
now proposes four services across worker1 and worker2: recommendationservice,
paymentservice, productcatalogservice and shippingservice. At five attempts per
fault type per service, this means60 attempts in four separate sessions, not15
total. The single-service scope and five-hour total below are historical only.
The expanded proposal is not live approval.

The same preparation run sheet
supersedes historical healthy-window selection below with fresh calm recordings
in a separate session, adds a calm-only dose check and a day2 drift check, and
specifies node-local expiry/owner-stop design and remaining implementation work.
The historical-data alternative below is retained as proposal history, not the
current collection instruction. No live operation is approved.

Date: 22 October 2026, Asia/Saigon. Status: proposal only; no execution approval.
TrainTicket remains frozen at `f98fad6`. Shared-model work remains future work.
No live queries, telemetry reads, model loading/fitting, injections or deployments
were performed to write this proposal.

## Decision and claim

Propose a local comparison on the Online Boutique lab: pooled Isolation Forest
(IF), pooled median/IQR rule, and per-service median/IQR rule, all calibrated at
the single fixed 2% healthy-row setting. This adds a second application to the
TrainTicket study if completed; it does not establish universal transfer.
Treat this as a prospectively declared follow-up informed by TrainTicket results.

Hypothesis: a local IF can identify faults on the injected service while keeping
healthy-time alerts acceptably low relative to the two statistical rules.
Report the measured trade-offs even if IF loses. Do not choose a new threshold,
confirmation length, fault strength or feature set from evaluation outcomes.
New fitting may reduce the old recommendationservice distribution mismatch, but
does not by itself explain or resolve it. Keep the old candidate unchanged;
this study produces separately identified local bundles, never a promotion.

## Data and learning boundaries

Use only approved sanitized aggregate lab metrics from the testbed; no business
records, raw logs/traces, secret material or protected test/holdout partitions.
The owner controls collection and injections. No LLM/Advisor receives raw data or
decides which fault to run. Analyze is inference-only; training is separate.

Exclude 9–12 October and the previously replayed capture ending 16 October.
For an unambiguous proposed cutoff, use timestamps at or after
2026-10-17T00:00:00+07:00, subject to provenance, coverage and prior-use review.
The quoted 61.57 hours is not an established supply of eligible, untouched data.
Do not reopen reserved partitions just because their timestamps qualify.

Select complete healthy acquisitions using the existing supplied rule:
frontend p95 <1 second and request errors <1%, with no fault, rollout, restart,
load change or unexplained gap. Check independent operational metadata; low
detector scores are not healthy labels. Bind the existing frontend histogram,
error numerator/denominator and traffic source from configuration. Reject absent
or invalid histogram support and zero-request windows, rather than calling them
healthy. Keep synthetic traffic at a recorded fixed rate across phases.

Declare exact eligible intervals before fitting or viewing evaluation scores:

| Portion | Minimum usable duration | Purpose |
| --- | --- | --- |
| Healthy fitting acquisition | 7 min warm-up +30 min fit +7 min purge +60 min calibration =104 min | Fit all three detectors and their fixed 2% cutoffs |
| Separate healthy evaluation acquisition | 7 min warm-up +120 min evaluation =127 min | False alerts and coincidence, never cutoff selection |
| Fault evaluation | 15 scheduled episodes | Five-minute primary and 15-minute secondary recall |

Choose the first chronologically eligible complete acquisitions after the cutoff;
save all exclusions with reasons. Do not concatenate gaps or count overlapping
rolling rows as independent samples. Stop as unavailable if support is lacking.
Newly collected healthy data is an operator-controlled alternative requiring
explicit collection scope, not an automatic fallback.

Keep the TrainTicket method: 60-second complete bins; six-bin rolling mean,
population standard deviation, difference and p95 with minimum-three support;
missingness resets; valid zero/extreme preservation; train-only median/IQR and
the existing numerical floors. Masks report quality, never become predictors.
IF stays 256 trees, max_samples=256, contamination=auto, seed42, one worker.
The per-service rule retains one pooled calibration cutoff after its separate
service scalers. Strict score > cutoff and conservative ties remain unchanged.

Exact feature equivalence is NOT established: TrainTicket used seven opaque
native channels/28 predictors. Before implementation, declare which lab metrics
can reproduce those meanings, units, cadence and aggregations. Do not substitute
different channels silently or use the 112-column zero-fill fallback. If an exact
layout is impossible, submit a named lab-local contract revision for review;
describe the comparison as the same method on a different representation.
The canonical 88-column frozen lab candidate is a separate reference, not a
drop-in replacement for this local benchmark. No binary is loaded in this review.

## Target, fault doses and dependencies

Historical target proposal: recommendationservice, worker .211, in the Online
Boutique lab. Current cluster/context, namespace, deployment, Pod/container UID,
cgroup, node and live resource bounds are unverified. Bind them in the executable
run sheet before approval; identity or placement drift means stop, not retarget.
One container/Pod and one active fault at a time; no host-wide stress or netem.
This design studies one service in a second application, not service-wide coverage.

Frontend -> recommendationservice -> productcatalogservice is a proposed critical
request path to verify from configuration. Inventory other callers, DNS, telemetry
collectors and any stores/queues before choosing a network selector. Never target
the control plane, datastore, management link, DNS or monitoring transport. No
retry/circuit-breaker/timeout configuration changes during the study.

Proposed bounded doses, subject to target-cap validation before execution:

| Fault | Episodes | Duration | Proposed dose |
| --- | --- | --- | --- |
| CPU stress | 5 | 120 s | Additional CPU demand capped at25% of target CPU limit; combined demand must fit the target allocation |
| Memory stress | 5 | 120 s | Additional resident allocation capped at10% of target memory limit; baseline usage plus allocation must stay below80% of limit |
| Network delay | 5 | 120 s | Fixed100 ms delay, no loss/jitter, restricted to the verified recommendationservice-to-productcatalogservice application path |

Do not translate CPU percentage to an unverified injector denominator. Pin exact
worker count/quota, memory bytes, network namespace/interface, peer/port selector,
tool/version and cleanup identity. If the available injector cannot enforce these
bounds, that fault is unavailable until reviewed implementation exists. Do not
increase weak doses because a detector failed to alert. No OOM or pod killing.

Use five blocks of CPU, memory, network in that fixed order. Record block/session
identity and timestamps; five blocks in one session are not five independent
acquisitions. No optional stopping based on good-looking scores. Do not replace
aborted episodes automatically; keep attempts, aborts and unavailable reasons.

## Timing, measurements and interpretation

Nominal onsets are20 minutes apart. Every onset needs the preceding seven
continuous minutes calm, complete and free of prior-fault rolling effects.
Keep observation to onset+15 minutes; fault removal at onset+2 minutes does not
end the observation window. Those later minutes remain recovery/follow-up, not
healthy negatives. A safety precheck may overlap recovered follow-up time.
If recovery is late, delay the next onset until seven clean minutes exist;
never shorten follow-up or inject on schedule into an unrecovered system.

Preserve fractional exact onset, actual actuator start/end and clock uncertainty.
Require two fully post-onset consecutive valid minute bins, with confirmation at
the second bin end. Report injected-service recall/delay at300 and900 seconds,
coverage/UNKNOWN, pre-existing alerts and prior-fault contamination. Incomplete
follow-up is unavailable, not a miss. Service indication is not causal diagnosis.
Two-minute injections need not be caught while active: confirmation may occur
120–180 seconds after fractional onset even without an extra detection delay.

Use the separate healthy evaluation for the same seeded5,000 random five-minute
pseudo-onsets and assigned-service coincidence calculation (seed42, fixed injected
service distribution); save exact draws. Group service events with exactly equal
confirmation timestamps into one incident; no adjacent-minute merging. Report
healthy row exceedance, grouped incidents/hour, service events, healthy-window
indications and coverage together. A persistent alarm can have few incident starts.
Any-service recall is secondary. No claim of superiority from the nominal2%
setting alone: evaluate actual healthy alert load. Give per-fault-family counts;
five episodes per family provide limited precision. Do not treat overlapping
pseudo-windows or session blocks as independent trials for uncertainty intervals.

## Stop, cleanup and recovery

Proposed monitor: evaluate every5 seconds with bounded query deadlines. Trigger
abort on frontend p95 >=1 second or errors >=1% over a complete rolling60-second
window, any target OOM/restart/not-ready condition, unexpected non-target impact,
identity drift, cap violation, missing/stale monitoring beyond two expected source
intervals, operator request or loss of control/monitor connectivity. Stale detection
latency depends on actual scrape cadence; record it, never imply five-second data
freshness from a five-second polling loop. No alerts from the tested detectors
control aborts. Aborted trials remain reported safety outcomes.

Before arming, demonstrate target-local expiry at120 seconds and an independent
owner stop path that works without the ChaosGen process/API or management network.
Target <=30 seconds from abort trigger to fault removal, with <60 seconds as the
outer acceptance bound; both are requirements, not measured claims. Frontend
recovery may take longer. A lost network connection must not leave indefinite
netem or stress active. No blind retry after timeout or ambiguous actuator status.

Owner recovery sequence:

1. Stop scheduling; record trigger and exact last known actuator state.
2. Stop only the experiment-owned stress process/cgroup; remove only its owned
   network rule. Repeated cleanup must converge safely. Preserve pre-existing
   qdisc/policy; never issue a broad qdisc delete, namespace purge or killall.
3. Read back independent actuator absence and target identity/resource state.
   API cancellation alone is insufficient proof that the remote fault stopped.
4. Observe frontend SLI, target readiness and dependency health for seven clean
   minutes. If cleanup or recovery is uncertain, end the session and investigate;
   no automatic restarts, destructive rollback or replacement injections.
5. Retain sanitized numeric/label/config evidence, including failed/aborted attempts.

Existing source inspection found a process-local DeadMansSwitch and CTK process
abort, not proof of independent remote cleanup. The generic SSH netem preview
adds/deletes a root qdisc without timed expiry and is unsuitable as this runbook's
partition-safe actuator. Existing CTK network rollback deletes a named fault,
but resource faults and independent expiry still need backend-specific rehearsal.
Do not advertise an executable emergency-stop script as ready; it was not found
or validated for this exact experiment. Proposed manifest/run sheet generation,
synthetic cap/identity/partition cleanup tests and an owner rehearsal precede
live approval. Credentials remain with the operator, never in the proposal.

## Time, cost and approval boundary

At20-minute spacing:7 initial calm minutes +14*20 minutes between onsets +15
minutes after the last onset =302 minutes, approximately5 hours2 minutes.
If follow-up means15 minutes after fault removal, reserve304 minutes instead.
Allow30–60 minutes preparation/rehearsal: about5.5–6 hours attended, longer after
any recovery delay. Missing historical healthy data adds at least231 minutes
of separate acquisition support plus scheduling/recovery gaps. Offline fitting
and report runtime are unmeasured. No new service, subscription or paid resource
is proposed; existing lab capacity and operator time are consumed. No zero-cost
or zero-downtime guarantee is made.

Next deliverable is an executable, locally checked run sheet with exact approved
targets, doses, metric declarations, healthy interval inventory, model/runtime
pins, monitoring queries and independently rehearsed stop/expiry paths. Present
that concrete artifact for final live approval. This document authorizes none of
those live operations. TrainTicket remains untouched throughout.

References: [fixed local protocol](eadro-local-comparison-protocol-20261021.md),
[follow-up measurements](eadro-local-followup-protocol-20261022.md),
[per-service baseline](eadro-per-service-protocol-20261022.md),
[current demo boundary](demo-working-plan.md), and
[TrainTicket freeze](eadro-freeze-and-socialnetwork-readiness-20261022.md).
