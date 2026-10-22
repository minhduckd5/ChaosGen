# TrainTicket freeze and SocialNetwork readiness — 2026-10-22

## Decision

TrainTicket results are frozen at scientific checkpoint `f98fad6`. No further
TrainTicket fitting, scoring, tuning or recording replay is authorized by the
current task. Preserve all four predeclared budgets, two-bin confirmation,
feature/floor definitions, source splits, original outputs and diagnostic
follow-ups. No new cutoff, confirmation length, floor or baseline duration
will be selected from these exposed recordings. Shared self-baseline work
remains documented future work unless the user explicitly requests it.

SocialNetwork is **UNAVAILABLE_FOR_UNCHANGED_EVALUATION**. The label schedule
alone rules out the existing five-minute primary recall. No metric payload,
archive member, model fitting or detector scoring was needed to establish this.

## Exact SocialNetwork findings

Read seven explicitly named, bounded experiment-label JSON files: three under
`SN Dataset/no fault` and four under `SN Dataset/data`. Healthy labels have
empty fault lists; each fault recording has nine supported, nonoverlapping
120-second injections. All timestamps remain in their stored numeric clock;
no filename-derived timezone conversion was applied.

| Fault recording | Episodes | Minimum follow-up before next onset/end | Maximum follow-up | Five-minute eligible |
| --- | ---: | ---: | ---: | ---: |
| SN.2022-04-17T181245D2022-04-17T183616 | 9 | 151.56 s | 162.96 s | 0 |
| SN.2022-04-17T183729D2022-04-17T190100 | 9 | 151.52 s | 162.95 s | 0 |
| SN.2022-04-17T190213D2022-04-17T192544 | 9 | 151.51 s | 162.97 s | 0 |
| SN.2022-04-17T192658D2022-04-17T195031 | 9 | 151.48 s | 162.94 s | 0 |
| Total | **36** | **151.48 s** | **162.97 s** | **0/36** |

The unchanged runner censors at the next injection or observed acquisition
end. A complete 300-second window is required before an episode can enter
five-minute recall, even if an early indication might occur. All 36 episodes
fail this prerequisite; they must not be reported as 36 misses or silently
extended across later faults. Fifteen-minute recall is also unavailable for
all 36. Metric validation could shorten follow-up further, never remove this
label-derived upper bound under the same rules.

| Healthy acquisition | Label faults | Maximum complete minute bins after 420-second warm-up |
| --- | ---: | ---: |
| SN.2022-04-20T182405D2022-04-20T184806 | 0 | 16 |
| SN.2022-04-21T105249D2022-04-21T111651 | 0 | 16 |
| SN.2022-04-21T153302D2022-04-21T155703 | 0 | 16 |

These are label-clock upper bounds after aligned minute-boundary trimming.
They are not certified scoreable feature counts: no metric member was read.
Full coverage, exported semantics, entity mapping and healthy feature quality
remain unverified.

## What “same recipe” permits

- Literally retaining TrainTicket's 30-minute fitting and 60-minute calibration
  portions cannot fit these separate acquisitions. Across all three, only 48
  complete post-warm-up minute bins are even possible per service; they cannot
  become one continuous history or supply both portions.
- The [earlier SocialNetwork design](adaptive-analyze-experiment-design-20261021.md)
  already proposed 15 usable minutes from one healthy acquisition for fitting
  and 15 from a different one for calibration. Label spans alone allow that
  shorter support recipe, conditionally on numeric coverage and semantics.
  It still cannot produce five-minute fault recall on any of the 36 episodes.
- A 2% cutoff does not solve the follow-up problem. Shortening the recall
  horizon, changing bin width/confirmation or allowing competing faults inside
  a window would create a different experiment, not the requested unchanged
  check. None was done. Simply switching to a two-minute horizon is also not
  equivalent: two fully post-onset minute bins confirm 120–180 seconds after a
  fractional onset, depending on its phase.

Consequently stop after readiness. No SocialNetwork adapter, new detector or
fresh scoring run is justified under the requested unchanged measurements.
There is no need to manufacture a second-system result for a dataset quota.

## Interpretation retained for the thesis

The defensible current result is a retrospective, single-application comparison
of a local IF and two specified statistical baselines, with measured healthy
exceedance, indication coincidence, grouping and previous-fault contamination.
It does not establish that local models generally beat rules, that an IF is
universally better, or that a shared model transfers across applications.
Keep the original any-service figures as historical diagnostics rather than
the primary detection headline.

The per-service rule's 176 zero-IQR scales and changed healthy behavior show
instability of this fitted representation/calibration recipe across recordings.
They do **not** prove that a 30-minute duration caused it or that every
30-minute baseline is inadequate. Constant features, floor handling, workload
shift and other possibilities have not been separated by a controlled study.
No post-hoc correction or duration study is performed on the frozen data.

Likewise, the inspected short RCAEval/Open5GS histories leave only a few bins
after the current warm-up; they are not literally shorter than warm-up plus
any imaginable baseline. Different short-history methods would require their
own development evidence and contract. TrainTicket alone also cannot provide
held-out cross-application shared-model evidence without a distinct compatible
source-training pool. The shared alternative remains future work, not a claim
that one particular future route is the only possible one.

## Evidence and boundaries

- [Exact label readiness evidence](evidence/socialnetwork-label-readiness-20261022.json)
  records the seven source SHA256 values, exact clocks, every episode and all
  healthy-support upper bounds.
- [Readiness audit source](evidence/socialnetwork-readiness-audit-20261022.txt)
  uses only the Python standard library with an exact seven-file read allowlist,
  bounded/schema-checked JSON, configured denial of network/process/discovery and
  an exclusive evidence output. No denial probes were attempted. It is an application audit guard, not an OS
  sandbox. It does not import an estimator or access TrainTicket telemetry.
- [Freeze verification](evidence/eadro-freeze-readiness-verification-20261022.json)
  pins the readiness evidence/audit and existing scientific artifacts. All 407
  Python source files still match the accepted previous full-suite receipt
  `scratch/repo-synthetic-z9yk4lxj/verification.json` (2,121 passed, five skipped,
  75.81749326341854% coverage). No new code-test run is claimed for this
  documentation/metadata-only task.
- No metric or archive payloads, raw logs/traces, secret files, held-out sources,
  live endpoint, source-data mutation, dependency installation or model
  promotion. No TrainTicket score or model was rerun.

Rollback of this checkpoint concerns documentation only; retain the scientific
artifacts and readiness evidence. No runtime, database or infrastructure state
was changed.
