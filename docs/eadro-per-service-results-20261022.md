# Eadro per-service baseline extra — 2026-10-22

The per-service baseline closes most of the injected-service detection gap at the original 2% calibration budget: 54/81 versus IF 56/81. Its healthy indication load is much higher, however: 16.01% of service-minutes exceed the cutoff and every sampled healthy five-minute window contains an indication somewhere. The simple statement that IF is twice as good no longer describes this comparison. These are diagnostic results on reused recordings, not an operating-point selection.

## Predeclared change

- [Protocol](eadro-per-service-protocol-20261022.md), byte pin `8c6cbb69dd165e92acf0a795a9a396bc5bb75d8e01a8c4f7a692e8e786936584`, recorded before new implementation/scoring. Earlier IF/pooled-rule outcomes were known; this is not fresh held-out evidence.
- Exactly one new method: separate median/IQR and the unchanged numerical floor per service/feature, fitted only on the same healthy 30-minute interval. Score is maximum absolute standardized deviation. Same 28 native values; quality masks remain outside predictors.
- All 27 services have 30 valid fitting rows and 60 separate calibration rows. The 30 rolling observations overlap and are not 30 independent workload trials. Twelve rows is an execution floor, not an adequacy certificate.
- One pooled cutoff AFTER per-service normalization, calibrated using all 1,620 healthy calibration rows at the fixed 0.5%, 1%, 2%, 5% budgets. Separate per-service cutoffs are not introduced: this isolates the change in usual-level estimation and retains a common overall calibration-row budget.
- Existing split, six-bin features, exact onsets, two consecutive fully post-onset bins, follow-up censoring and same-timestamp grouping are unchanged. No Eadro-based tuning of cutoffs, confirmation length, floors or fitting duration.
- All eight committed reference points and the exact 5,000 pseudo-onset/service-assignment plan match. Original row scores/events/thresholds also match after excluding only input-manifest hash metadata.
- Service/domain changes and insufficient per-service support stop without a pooled fallback. Missing feature values remain UNKNOWN. Same approved aggregate numeric metrics/labels only; no raw logs/traces, extra datasets or live operations.

## Original 2% budget, all three methods

| Measure | Pooled IF | Pooled median/IQR | Per-service median/IQR |
| --- | ---: | ---: | ---: |
| Injected-service five-minute indications | 56/81 (69.14%) | 25/81 (30.86%) | 54/81 (66.67%) |
| Any-service five-minute indications | 69/81 (85.19%) | 47/81 (58.02%) | 81/81 (100.00%) |
| Healthy-window indication: any service | 66.98% | 33.20% | 100.00% |
| Healthy-window indication: assigned service | 3.48% | 1.34% | 16.18% |
| Healthy service-minute exceedance | 106/3429 (3.09%) | 67/3429 (1.95%) | 549/3429 (16.01%) |
| False service-alert events | 20 | 15 | 16 |
| Grouped false incidents | 19 | 15 | 13 |
| Grouped false incidents / wall-clock hour | 8.98 | 7.09 | 6.14 |
| Healthy scoreable coverage | 3429/3429; 0 UNKNOWN | 3429/3429; 0 UNKNOWN | 3429/3429; 0 UNKNOWN |

Only 13 grouped incidents in 127 healthy minutes can coexist with a 100% healthy-window indication rate. A long elevated streak confirms once and can remain elevated through many later windows. Thus incident-start frequency is not time spent in alarm, and low incidents/hour alone cannot establish a clean detector. Row exceedance includes unconfirmed single bins and is not confirmed-alarm occupancy; the healthy-window statistic separately applies the unchanged two-bin rule.
The assigned-service control follows the frequency of injected-service labels; it is not a per-service causal false-positive probability. One later healthy acquisition and overlapping samples do not support an independent-trial population interval. Do not subtract the healthy rate from fault recall as a correction.

## Every predeclared point

| Method | Calibration budget | Actual calibration exceedances | Injected-service indications | Any-service indications | Grouped healthy incidents/hour | Healthy service-minute exceedance | Healthy assigned-service window indication |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| isolation_forest | 0.50% | 8/1620 | 55/81 | 61/81 | 6.14 | 1.46% | 1.38% |
| isolation_forest | 1.00% | 16/1620 | 56/81 | 64/81 | 9.45 | 2.27% | 2.64% |
| isolation_forest | 2.00% | 32/1620 | 56/81 | 69/81 | 8.98 | 3.09% | 3.48% |
| isolation_forest | 5.00% | 81/1620 | 57/81 | 77/81 | 11.81 | 5.02% | 5.32% |
| median_iqr | 0.50% | 8/1620 | 19/81 | 25/81 | 1.42 | 0.50% | 0.30% |
| median_iqr | 1.00% | 16/1620 | 22/81 | 36/81 | 4.25 | 1.46% | 0.88% |
| median_iqr | 2.00% | 32/1620 | 25/81 | 47/81 | 7.09 | 1.95% | 1.34% |
| median_iqr | 5.00% | 80/1620 | 31/81 | 66/81 | 12.28 | 3.56% | 3.00% |
| per_service_median_iqr | 0.50% | 7/1620 | 2/81 | 48/81 | 2.36 | 0.82% | 1.18% |
| per_service_median_iqr | 1.00% | 15/1620 | 4/81 | 53/81 | 3.31 | 1.40% | 1.74% |
| per_service_median_iqr | 2.00% | 31/1620 | 54/81 | 81/81 | 6.14 | 16.01% | 16.18% |
| per_service_median_iqr | 5.00% | 81/1620 | 65/81 | 81/81 | 10.87 | 19.34% | 19.62% |

![Three-method comparison including persistent healthy alert load](evidence/eadro-per-service-20261022.svg)

[Exportable SVG](evidence/eadro-per-service-20261022.svg). Lines follow increasing calibration budgets, not a fitted/interpolated performance envelope. Equal calibration-row targets do not imply equal held-out false-incident rates. The third panel exposes healthy exceedance load rather than incident starts alone.
At 5%, the new baseline has higher injected-service indication (65/81) than IF (57/81), with much higher healthy row exceedance (19.34% versus 5.02%). At 0.5%/1%, its matched indication is only 2/81 and 4/81. There is no uniform recall winner across all budgets, and no budget was selected from these observations.

## Fixed scale warning and limitations

- 176 of the 756 service/feature scales have zero IQR and use the retained numerical floor. All scales are finite. Cutoffs in scaled-score units are very large and change sharply between budgets; these magnitudes are not physical units or comparable between detectors. This is a warning about scale stability, not a proved attribution of every false indication to one feature.
- The new statistical rule is still one specific baseline: maximum deviation after per-service scaling, with a pooled cutoff. These results do not establish the best possible robust per-service detector, a shared detector, or a reason to retune numerical floors using the exposed final faults.
- All 81 five-minute windows are temporally eligible; injected-service indication is not causal root-cause accuracy. Seventy-two windows retain previous-fault rolling dependencies. The same one healthy recording supplies only 57.15 service-hours and 127 wall-clock minutes.
- The original any-service score is especially weak for the new baseline: both fault indication and healthy-window indication are 100% at 2%/5%. Do not present that as successful fault detection.
- Current evidence supports comparing the tradeoff, not the blanket claim that IF is twice as good. At the original 2% budget IF has similar injected-service indication with much lower healthy indication load. No universal or statistically certified production ranking follows.

## Per-recording injected-service indications at the original 2% budget

| Recording | Pooled IF | Pooled rule | Per-service rule |
| --- | ---: | ---: | ---: |
| TT.2022-04-17T212101D2022-04-17T230842 | 7/9 | 4/9 | 6/9 |
| TT.2022-04-18T102520D2022-04-18T121301 | 6/9 | 3/9 | 8/9 |
| TT.2022-04-18T121515D2022-04-18T140256 | 6/9 | 3/9 | 8/9 |
| TT.2022-04-18T150729D2022-04-18T165511 | 6/9 | 2/9 | 5/9 |
| TT.2022-04-18T165807D2022-04-18T184548 | 6/9 | 2/9 | 5/9 |
| TT.2022-04-18T184759D2022-04-18T203539 | 6/9 | 3/9 | 8/9 |
| TT.2022-04-18T203805D2022-04-18T222547 | 6/9 | 3/9 | 7/9 |
| TT.2022-04-18T222801D2022-04-19T001541 | 6/9 | 2/9 | 6/9 |
| TT.2022-04-19T001753D2022-04-19T020534 | 7/9 | 3/9 | 1/9 |

## Unavailable cells and shared-model feasibility

| Item | Status/reason |
| --- | --- |
| A/B for all methods/budgets | Unavailable: local-only native lane, no verified compatible shared bundle |
| Neighbor matching | Unavailable: no verified dependency graph |
| 15-minute indication/delay | Unavailable for all 81 windows at every budget: competing onset/end before 900 seconds |
| Between-recording healthy uncertainty | Unavailable: only one healthy evaluation acquisition |
| Fresh confirmatory performance | Not established: these recordings already influenced the follow-up questions |

[Self-baseline shared-model feasibility](self-baseline-shared-feasibility-20261022.md) records the source-by-source assessment: TrainTicket has enough verified time for a retrospective experiment; SocialNetwork is conditional on validating separate roughly 24-minute acquisitions; inspected RCAEval TT/Open5GS histories are too short under the current seven-minute warm-up. Unknown/held-out sources stay unknown/reserved. No additional source payload was opened.

## Evidence, verification and reproduction

- Actual run: `scratch/eadro-local-_5o_tcnq`. [Complete measurements, per-service fit support and identical random sample plan](evidence/eadro-per-service-results-20261022.json), SHA256 `4505fc3805e1d3aff1ce30dd086458a4af9bd0650db56aa0df100e092ef1aaa9`.
- [Exact prepared input manifest](evidence/eadro-per-service-inputs-20261022.json) retains all selected metric/label byte hashes. [Execution/source/result/plot verification](evidence/eadro-per-service-verification-20261022.json). The driver verifies protocol pins before numeric preparation, uses exclusive exact-byte output writes and the unchanged bounded numeric-read guard.
- Python 3.12.5; NumPy 2.3.2; pandas 2.3.1; scikit-learn 1.8.0. Plot uses existing Matplotlib 3.11.0. No dependencies installed.
- Synthetic fixtures passed the new seven-case checks: different normal levels, zero/flat scales, finite support, no-fit-on-invalid-support, scope/service denial, calibration/fitting separation, preserved references, fault-value independence and missing-score UNKNOWN.
- full: 2121 passed, 5 skipped, 0 failed, 0 errors; coverage 75.81749326%, full_gate_passed=True; `scratch\repo-synthetic-z9yk4lxj/verification.json`. Focused subset coverage is not a full-gate claim.
- candidate_pinned_focused: 76 passed, 0 skipped, 0 failed, 0 errors; coverage 11.80149284%, full_gate_passed=False; `scratch\repo-synthetic-v_gdvyqp/verification.json`. Focused subset coverage is not a full-gate claim.

Reproduce using the [original numeric command](eadro-local-results-20261022.md) with both `--followup --per-service`. Render `per-service.json` with `scripts/plot_eadro_followup.py --input scratch/eadro-local-_5o_tcnq/per-service.json --output scratch/eadro-per-service-replot.svg` in the existing plotting runtime. Each execution creates fresh output; it refuses replacement.

No cutoff, confirmation length, floor or duration was chosen from Eadro. Future tuning needs separate development data and an untouched later evaluation. No shared-model admission, runtime default, frozen candidate, source data or infrastructure state changed. Rollback leaves this offline extra unused and retains evidence.
