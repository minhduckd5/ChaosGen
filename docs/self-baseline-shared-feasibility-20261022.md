# Self-baseline shared model: feasibility with the recorded healthy support

Date: 2026-10-22. This is a code/documentation review, not a new shared-model
implementation, permission to open further payloads, or evidence of transfer.

**Conclusion:** enough verified time exists for a retrospective TrainTicket
experiment. SocialNetwork is a plausible smaller, conditional case. Inspected
RCAEval TrainTicket cases and Open5GS are too short under the existing feature
and split rules. The other sources mostly have unknown usable durations or
different task/provenance constraints. There is no validated shared source
bundle today; enough target history alone does not create one.

**Later label-readiness update, 2026-10-22:** the [SocialNetwork check](eadro-freeze-and-socialnetwork-readiness-20261022.md) verifies empty-fault healthy labels with at most 16 post-warm-up minute bins each, but finds 0/36 fault episodes eligible for the current five-minute recall window. Thus SN cannot provide the proposed unchanged second-system evaluation, even if its shorter baseline/calibration support later proves numerically valid. TrainTicket is now frozen; the shared alternative stays future work unless the user requests it.

## What the alternative changes

Each system/service would build a frozen center/scale from its own separately
declared healthy support. Compatible baseline-relative features could then
enter a shared detector. Positive constant unit gains can cancel if signal
meaning, aggregation and scale/floor treatment agree. Counter/rate/quantile
semantics, sampling, denominator definitions and entity scope still matter.
This is a new profile/contract and comparison, not current experiment A, which
uses source-frozen preprocessing without target baseline learning. Current B
changes only the cutoff; it cannot silently acquire new preprocessing either.

Baseline construction is an explicit adaptation operation producing immutable
versions. Inference never recomputes it from the analysis/fault window. Source
normalizers can be learned within their training folds, but target normalizers
need their own permitted healthy support and must exclude evaluation. Target
cutoff calibration, if used, needs separate healthy support after the applicable
dependency purge, or a separate verified acquisition. All copies of a held-out
application remain out of shared detector training; providing target baseline
history is not permission to train the shared detector on that application.

A shared detector can keep a source-derived alert cutoff; target cutoff calibration is optional in that variant. It would still need target baseline construction, but it does not automatically require the current local-model 30-minute fitting plus 60-minute calibration recipe. Those durations are experimental choices, not universal prerequisites. Short-history adequacy must be tested on separate development data rather than inferred from the present local-fit recipe.

For this review, use the existing 60-second bins, six-bin rolling features and
420-second warm-up/dependency policy. Do not shorten these rules using final
Eadro results. A different raw-resolution/short-baseline profile would require
new development validation and its own contract.

## Best-supported cases

| Application/source | What is actually known locally | Approximate usable support under current rules | Feasibility |
| --- | --- | --- | --- |
| Eadro TrainTicket | Two healthy archives of about 2 h 15 min each, all 27 numeric service streams and empty-fault label metadata validated in approved execution | Existing first archive already supplies 30 fitting minutes, seven-minute purge and 60 calibration minutes after warm-up; second supplies 127 untouched healthy evaluation minutes | Enough time for a retrospective baseline-relative experiment. Statistical stability and cross-system compatibility still need validation. Retrospective healthy acquisitions are later than the faults |
| Eadro SocialNetwork | Three archive names span about 24 min each (about 72 min total); file-size/metadata review only | At most about 17 one-minute rows per service after seven-minute warm-up in each acquisition, before boundary trimming/gaps. The prior design proposes 15 usable minutes in separate fit/calibration acquisitions | Conditional pilot: one whole acquisition for baseline, another for calibration, third for healthy evaluation if labels, clocks and coverage validate. Do not concatenate into 72 continuous minutes or claim a stable tail from 15–17 correlated rows |
| RCAEval inspected TrainTicket RE1/RE2 cases | Bounded earlier previews show 8- and 12-minute pre-fault spans; full continuity/healthy support not certified | Upper bounds of roughly one and five one-minute rows after seven-minute warm-up; boundaries/gaps can reduce them further | Too short for the existing per-service execution minimum of 12 rows, much less separate reliable calibration. This does not establish durations of all RCAEval applications/cases |
| Open5GS | Documentation describes a ten-minute pre-fault phase and fresh cluster per fault acquisition; actual approved mappings/support still need validation | At most three one-minute rows after seven-minute warm-up, before trimming/missingness | Too short under this recipe. Repeated clusters do not give one target cluster a longer observed past. Pooling them would estimate a population prior under a new design, not the target's own history |

Ten minutes may yield a provisional raw center/scale under a different design.
That is not evidence that a 28-feature normal range, low alert cutoff, daily
workload coverage or drift behavior is reliable. More frequent stored samples
do not turn a ten-minute workload into hours of independent history.

The 12-row fit/calibration limit is an execution floor, not a recommended minimum
for reliable baselines. For an individual service, 15 calibration rows have
1/15 = 6.67% empirical resolution; the conservative 2% rule permits zero observed
exceedances. Even 60 rows only give 1.67% resolution. Pooling services increases
the row count for a system-wide cutoff but does not establish independent
observations, per-service tail accuracy or consistent coverage across workloads.

The [per-service statistical extra](eadro-per-service-results-20261022.md) also gives a stability warning: even its fixed 30-minute fitting interval has 176 zero-IQR feature scales across 756 service/feature combinations. That experiment is not a shared detector, but it shows why having enough elapsed time does not guarantee a usable scale for every feature. Its numerical-floor recipe was retained, not tuned against the exposed fault recordings.

## Remaining sources from the 12-source inventory

| Source | Healthy support in the reviewed evidence | Disposition for this proposal |
| --- | --- | --- |
| aiops-challenge-2020 | Healthy spans, exact signal meanings and permitted numeric provenance unresolved | Unknown/blocked; absence of a fault label is not a healthy certificate. Public availability does not waive the data policy |
| cloud-opsbench | Case/snapshot material; continuous healthy time series not established | Not ready for this temporal baseline profile |
| gaia | Normal row labels documented, usable intervals and physical/service meanings unresolved | Reserved whole-source holdout; no payload reopening or reassignment |
| lo2v2 | Correct-only tests documented as 20–180 seconds, with short gaps | Individual tests are shorter than the seven-minute warm-up. Do not bridge unrelated tests into fictitious continuous support |
| loghub | Normal/anomaly sessions or blocks in some subsets; no verified service-minute metric grid | Different task; outside this numerical baseline contract |
| multidimension | Healthy spans/cadence/metric meanings and permitted provenance unresolved | Unknown; no 60-second series may be invented from timestamp-shaped filenames |
| nezha | Separate fault-free construction phase documented; duration and clocks unresolved | Candidate after metadata/semantic review, not established usable support; duplicate applications retain the same split role |
| petshop | Explicit noissue metric files documented; durations, cadence and unit/aggregation meanings unresolved | Potential candidate, availability unknown rather than presumed sufficient |
| traintickettrace | Clean reference version documented; local usable history/episode timing unverified | Reserved whole-source holdout; do not reopen for this task |

The frozen lab reference is not a thirteenth independent public application.
Earlier notes quote 61.57 hours of baseline capture, but approved healthy
provenance/reserved portions must establish usability; there are no verified
labeled lab fault episodes here. This review opens no lab capture and does not
turn the compatibility reference into shared training or recall evidence.

## What must happen before trying the alternative

1. Define the new relative feature contract, per-service/system baseline scope,
   zero-IQR handling, baseline age/update policy and insufficient-history outcome.
   Exact physical unit names may be unnecessary for compatible deviation-only
   channels; verified quantity/temporality/aggregation compatibility remains
   necessary. Capacity features still require a valid limit denominator.
2. Use separately declared development data to assess baseline-length stability,
   workload coverage and out-of-sample alert behavior. Do not choose a duration,
   floor, cutoff or confirmation length to improve these already exposed Eadro
   fault results. Existing Sock Shop development reservation is not yet proof
   of enough permitted healthy support; verify that before proposing execution.
3. Retain whole-application/acquisition splits. Freeze the trained shared bundle,
   baseline recipe and any calibration rule before a new untouched evaluation.
   Leave short/unverified histories explicitly unavailable or limited evidence;
   no automatic fitting on the current inference window.

This assessment supports feasibility, not a universal minimum number of minutes,
an operational deployment claim, a new source selection or automatic routing.

## Local evidence used

- [All-source inventory](adaptive-analyze-dataset-inventory-20261021.md): signal
  and healthy-support uncertainty, provenance and protected holdouts.
- [Step 2B metadata table](adaptive-analyze-step2b-20261021.md): SN filenames and
  sizes, Open5GS phases, source boundaries. Historical assignments there were
  superseded by the revised application split.
- [Revised design](adaptive-analyze-experiment-design-20261021.md): disjoint
  acquisitions, shorter conditional SN recipe, TrainTicket held out globally.
- [TrainTicket declaration review](trainticket-declaration-review-20261021.md):
  sampled RCAEval 8/12-minute spans and unresolved semantics.
- [Approved local execution](eadro-local-results-20261022.md) and its pinned
  input manifest: validated TT coverage and original fixed split.
- [Semantics/scaling review](shared-model-semantics-review-20261022.md): algebra
  and why source-frozen scaling does not cancel a target-only unit change.

Only these documents and existing source/evidence were inspected for this
feasibility review. No extra public dataset member or protected holdout was read.
