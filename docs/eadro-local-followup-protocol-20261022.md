# Eadro TrainTicket follow-up: service match, coincidence and alert tradeoff

Recorded before implementing or scoring these new measurements, 2026-10-22.
The earlier 2% results are already known. This is a predeclared diagnostic
follow-up on reused recordings, not a new independent confirmatory test.

## Inputs and learning

Use exactly the approved local-only numeric acquisitions, representation,
split, preprocessing, seed and estimator settings in protocol commit `48a3129`.
Keep the original experiment and its stored results intact. Fit each detector
on the same first healthy archive's 30-minute fitting interval. Obtain scores
on its separate 60-minute calibration interval. Never learn from the second
healthy archive or fault values. A/B remain unavailable. Unknown units remain
opaque and local-only; no runtime or shared-model gate is relaxed.

Use strict score > cutoff, with cutoffs set by the same conservative order
statistic at row-exceedance targets 0.005, 0.01, 0.02 and 0.05. Ties may make
actual calibration exceedance lower. No level is selected using evaluation
results. This equalizes calibration row budgets, not necessarily evaluation
false-incident rates. Report both and plot the actual evaluation tradeoff.
The 2% point must reproduce the existing comparison from the same execution.

## Service match and timing

Report both any-service and exact injected-service five-minute indications.
Resolve each experiment label's container through the existing exact alias
map and compare it with the scoped service identity. No suffix stripping,
neighbor guessing, log/trace reads or inferred dependency graph. Neighbor
results are explicitly unavailable without a verified graph. Retain exact
fractional onset, fully post-onset bins, two consecutive valid bins, bin-end
availability, and competing-fault/recording-end censoring. Service match is
not causal attribution; rolling contamination remains reported. Fifteen-minute
measurements remain unavailable when follow-up is insufficient.

## Healthy-window coincidence

Use the same untouched second healthy acquisition after the seven-minute
warm-up. Draw 5,000 pseudo-onsets uniformly over the continuous time interval
whose following 300 seconds remain observed. Use NumPy default_rng seed 42;
use identical onsets across detectors and cutoff levels. Require complete
observation and scoreable support for all services in each window, otherwise
report it unavailable. Re-run the same post-onset two-bin rule inside each
window, including ongoing elevated values just as in fault-window scoring.

For each pseudo-onset also draw one service from the list of 81 injected
services, with replacement, using the same generator after generating all
onsets. This matches the fault-label service-frequency distribution, without
using detection outcomes. Report any-service and assigned-service coincidence
separately. Save exact pseudo-onsets/assigned services and a hash. Windows
overlap and come from one recording: no independent-trial confidence interval
or Poisson assumption, no subtracting coincidence from recall as a correction.

## Incident grouping and plot

On the entire healthy evaluation interval, use the existing per-service
confirmed-streak events. Group all events sharing exactly the same confirmation
timestamp (minute bin end) as one incident, regardless of service. Do not merge
adjacent-minute events or bridge gaps. Report service events, grouped incidents,
both per wall-clock hour, service-hours, coverage and row exceedance. This is a
fixed simple aggregation, not validated operational incident correlation.

Produce a static exportable SVG: any-service and injected-service five-minute
detection versus grouped healthy incidents per wall-clock hour; label each
calibration budget. Report all four points, even dominated points. No winner
selection, post-hoc parameter tuning, model promotion or routing.

## Acceptance and boundaries

Synthetic checks cover wrong-service alerts, scoped label matching, exact onset,
gaps/UNKNOWN, incomplete follow-up, coincidence reproducibility/eligibility,
grouping ties versus adjacent minutes, cutoff ties/budgets and fault-value
independence of calibration. Before committing, complete the full synthetic
repository suite on final sources and retain coverage/source-pin evidence.
Use the existing narrow numeric-read boundary; no raw logs/traces, live systems,
secrets, source-data writes or new dependencies. Pin this protocol's exact bytes
before execution. Save reviewable outcomes and original measurements separately.
Rollback leaves the offline runner unused and retains evidence; no operational
state changes require rollback.
