# Eadro TrainTicket local comparison: predeclared revision

User approved exact-onset correction, a local-only unknown-unit lane, and C
versus the statistical baseline on all verifiable Eadro TT fault recordings.
This protocol is recorded before new fault-value inspection or scoring. It
supersedes physical-unit admission only for this explicitly local experiment.
The existing physical feature contract and frozen candidate are unchanged.

## Fixed inputs and representation

- Target domain: `eadro-tt-2022-native-v1`. Never mix RCAEval or other deployments.
- First labeled healthy archive: TT.2022-04-21T105158D2022-04-21T130705.tar.xz.
  After the 420-second warm-up, fit 1,800 seconds; purge 420 seconds; calibrate
  on the following 3,600 seconds. Preserve the previously drafted source-clock
  boundaries. B/C calibration sharing is irrelevant while B is prohibited.
- Second labeled archive: TT.2022-04-21T153246D2022-04-21T174753.tar.xz, untouched
  healthy false-alert evaluation, excluding its initial 420-second warm-up.
- All nine listed fault acquisition folders with verified matching label metadata
  are candidates. Report exclusions or unsupported labels; never select by scores.
  Generic TT-no-fault.txz stays excluded because its individual healthy-label
  metadata was not established. No new healthy source is chosen after scoring.
- Read only metric CSVs and experiment-label JSON, including explicitly named
  metric members inside the two archives. Never open log/trace member payloads.
- Use all seven exported columns: cpu_usage_system, cpu_usage_total,
  cpu_usage_user, memory_usage, memory_working_set, rx_bytes, tx_bytes. Values
  remain opaque local numeric observations: no physical conversion, counter
  differentiation, inferred denominator, or addition of components.
- Complete 60-second bins take the mean of 60 distinct one-second stored samples.
  Missing/nonfinite channel values make that channel's bin missing. Preserve valid
  zeros/extremes. Record missing timestamps, duplicates and malformed inputs.
- Six-bin rolling mean, population std, one-bin difference and p95, minimum three
  observations, resetting at missing bins. This makes 28 named native predictors
  and 28 quality masks; masks do not enter either estimator. This is a separate
  local-native contract, not the canonical 88-column physical contract.
- Both detectors use the same pooled system training rows and train-only median
  and IQR. For unknown native scales the numerical denominator is
  max(IQR, max(abs(healthy fit values))*1e-9, 1e-12), per feature. These floors are
  numerical guards only, with no claimed physical meaning. No per-service model
  or scaler is introduced in this slice. Record this pooled-baseline limitation.
- IF: 256 trees, max_samples=256, contamination=auto, one worker, seed 42.
  Baseline: maximum absolute scaled deviation. Same strict threshold operation
  and at most 2% healthy calibration-row exceedances; no outcome-based tuning.

## Enforced admission and measurements

Native profiles/results carry `local_only_unknown` and the exact target domain.
They may feed only C and its median/IQR baseline. Source fitting, transfer A,
threshold-only B, physical-profile mixing and cross-domain reuse must fail or
produce explicit unavailable outcomes before any prohibited learning/scoring.
No runtime registry/model promotion is added; native scoring checks its scope.

Keep the exact numeric fault onset separately from the aligned bin window. The
first eligible detection bin begins at ceil(onset/60)*60; two fully post-onset
valid bins are required. Confirmation is the second bin's start+60, and delay
subtracts the unrounded onset. Retain exact follow-up censoring at the next
fault onset or observed acquisition end; never extend across another fault.
Do not assign one fault's aftermath to healthy negatives.

Primary recall is a sustained anomaly indication within 300 seconds, secondary
900 seconds where uncensored. It is not causal proof that each new injection
caused a fresh alert. Report rolling-history contamination by preceding faults,
per-recording outcomes, scoreable coverage, missing inputs, delays and false
events per scoreable entity-hour on the untouched healthy archive. Give pooled
episode Wilson intervals as descriptive only and acquisition-cluster bootstrap
intervals when at least two usable recordings exist. Different recordings are
not proof of independently reset systems; one healthy evaluation recording
cannot support a between-recording false-alert confidence interval.

A/B remain unavailable, including their baseline cells. Local results answer
only whether the pooled IF outperforms this pooled robust baseline on this
stored Eadro representation. They do not settle shared-versus-local transfer.

## Verification and execution order

Implement and synthetically test exact fractional/non-minute starts, delay
arithmetic, post-onset continuity, censoring, unchanged aligned cases, lane/scope
denials, valid zeros, spikes, missingness, and native rolling arithmetic parity.
Run the repository gate and candidate-pinned focused checks before public fitting.
Then prepare all allowed numeric inputs, pin their full selected metric/label
bytes and declarations, validate clocks/header consistency/duplicates/labels,
and run the fixed comparison. Record all unavailable results and reasons.
No raw-data mutation, lab collection, live operation or fault injection.

Rollback leaves the offline runner unused and preserves all evidence; no source
data, existing candidate, service or infrastructure state needs rollback.
