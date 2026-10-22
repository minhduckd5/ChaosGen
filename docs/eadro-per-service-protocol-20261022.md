# Eadro per-service statistical baseline: predeclared extra

Recorded 2026-10-22, after commit `af6a896` and before implementation/scoring
of this extra. Previous pooled IF/statistical outcomes are known. This remains
diagnostic work on reused final recordings, not a fresh confirmatory test.

## Exactly one new baseline

For each service, fit a separate median and IQR for the same 28 native rolling
values on that service's rows from the previously fixed 30-minute fitting
interval in the first labeled healthy archive. Keep the same per-feature
numerical floor: max(IQR, max(abs(healthy fit values))*1e-9, 1e-12). Score with
the maximum absolute standardized value. Report zero-IQR/floored features.

Use source/run-scoped input identities and the existing exact service aliases
to bind each service to the same local domain across these recordings. Unknown
service/domain or insufficient support must not use the pooled model as a
fallback. Require the existing 12-row execution minimum separately per service
for fitting and calibration; this is not a statistical adequacy certificate.
Report actual per-service counts. No masks as predictors, unit conversion,
feature selection, per-service IF or shared-model admission changes.

Retain ONE pooled calibration cutoff per budget after per-service scaling.
Calibrate on all valid service rows from the same separate 60-minute healthy
calibration interval. This isolates the change to normal-level estimation;
it does not also introduce 27 separate cutoff estimators with 60-row tails.
The overall row budgets remain 0.5%, 1%, 2%, 5%, with strict score > cutoff
and conservative ties. Show every budget, never choose a winning cutoff.

## Unchanged evaluation and controls

Keep the prior fit/calibration/evaluation split, seven-channel/28-value layout,
six-bin features, exact onsets, two fully post-onset valid bins, bin-end
confirmation, follow-up censoring, and simultaneous-confirmation incident
grouping. Do not change cutoff levels or confirmation length using Eadro.
Retain all existing pooled IF and pooled-rule points unchanged as references.

Report exact injected-service and any-service five-minute indications, valid
coverage/UNKNOWN, healthy row exceedance, grouped false incidents per wall-clock
hour and the same seeded 5,000 healthy pseudo-onsets/service assignments from
the previous follow-up. No new random sample, Poisson estimate or independent
window confidence interval. Report per-recording outcomes and all unavailable
cells, including A/B, neighbors and censored 15-minute windows.

The 72 prior-fault rolling overlaps and one roughly two-hour healthy evaluation
recording still limit interpretation. Service-specific normalization does not
establish causality, independent recovery trials or production usefulness.
No retuning on these final recordings; cutoff/confirmation tuning needs a
separately declared development dataset and later untouched evaluation.

## Acceptance and execution boundary

Synthetic tests must show that the same native value can be normal for one
service and abnormal for another, fit/calibration separation, finite floors
for flat healthy values, valid zeros, missing values/UNKNOWN, scope/unknown
service denial without fallback, correct exact-service scoring, unchanged
reference points, and fault-score/value independence of fitting/cutoffs.
Run focused candidate-pinned checks and the full repository synthetic gate
on final sources before committing. Pin this protocol before numeric reads.

Only the same approved Eadro aggregate numeric CSVs and experiment labels may
be read through the existing bounded reader; no raw logs/traces, new sources,
live operations, secret access or input writes. Save distinct output files,
source/input/protocol hashes and a three-detector exportable comparison plot.
Rollback leaves this offline extra unused and preserves prior artifacts.

## Parallel feasibility review, not a shared-model implementation

Use saved source inventory, label/coverage reports and collection documentation
to assess available healthy durations per dataset. Do not inspect additional
public payloads or protected holdouts. Distinguish execution feasibility from
reliable baseline/threshold estimation; overlapping rolling rows are not
independent samples. A future self-baseline shared representation needs a new
contract, target healthy history, scale-aware floors, verified signal meaning
and aggregation, and a revised split separating baseline construction from
calibration/evaluation. It is not the existing no-target-baseline experiment A.
