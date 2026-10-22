# Eadro local diagnostic follow-up â€” 2026-10-22

The any-service headline needs to be read against frequent sustained indications in the healthy system. Exact injected-service matching still favors IF in this stored-data comparison, with a substantial false-incident load. This is diagnostic evidence on reused recordings, not fresh held-out evidence or causal proof.

## Predeclared design and execution

- [Protocol](eadro-local-followup-protocol-20261022.md) was written and byte-pinned before implementing/scoring the new measurements. SHA256 `28706349c05d3597cbe7ec445afdf1d89284f62ef91338a400ff2b42af8d5a6b`. The original outcomes were already known, so predeclaring this follow-up does not create a fresh test set.
- Same 11 approved numeric acquisitions, 27 services, first healthy fit/calibration intervals and second healthy evaluation recording. No new source, units, feature, fitting rule, seed, model or score definition.
- Each detector was fitted with the original recipe to recover calibration scores; its model ID, center and denominators match the original. Cutoffs use calibration only. Evaluation reuses frozen row scores. The 2% point exactly replays original portion metrics; the whole original experiment also matches the prior run, apart from its input-manifest file-hash metadata.
- Exact injected service is resolved from each fault label through the existing exact container alias. No guessed neighbors. Source/run-scoped identity prevents cross-recording matches.
- Healthy coincidence: 5,000 uniformly sampled continuous pseudo-onsets with full five-minute follow-up; seed 42, identical onsets and assigned services for both detectors/all cutoffs. Assigned services follow the 81 fault labels' service-frequency distribution. All 5,000 windows were scoreable and eligible at every point.
- Each random window restarts the same fully post-onset, two-consecutive-bin rule used for faults. It can count an ongoing elevated state; it does not require a fresh transition. This is why window coincidence is not inferred from a Poisson incident-arrival rate.
- Incidents merge exactly simultaneous service confirmations at the minute bin end. Adjacent minutes remain separate. This is a fixed simple grouping, not validated operational incident correlation.
- The healthy evaluation lasts 127 minutes, totaling 57.15 service-hours. Event counts are not independent incident trials. Random windows overlap within this one recording; no independent-trial or between-recording uncertainty range is claimed.

## Original 2% setting under stricter measurements

| Measure | Isolation Forest | Median/IQR |
| --- | ---: | ---: |
| Any-service five-minute indications | 69/81 (85.19%) | 47/81 (58.02%) |
| Exact injected-service indications | 56/81 (69.14%) | 25/81 (30.86%) |
| Healthy random-window coincidence: any service | 3349/5000 (66.98%) | 1660/5000 (33.20%) |
| Healthy random-window coincidence: assigned service | 174/5000 (3.48%) | 67/5000 (1.34%) |
| False service-alert events | 20 | 15 |
| Grouped false incidents | 19 | 15 |
| Grouped false incidents / wall-clock hour | 8.98 | 7.09 |
| Healthy evaluation row exceedance | 3.09% | 1.95% |

The assigned-service healthy rate uses the empirical injected-service mix, rather than treating each of 27 services as equally likely. It is a descriptive control from a different, later healthy recording; subtracting it from fault recall would not yield a validated corrected recall.
Grouping only removes one simultaneous pair at the 2% IF point (20 service events to 19 incidents); it removes none from the 15 baseline events. False load therefore remains about nine versus seven grouped incidents per wall-clock hour. This does not establish a statistically meaningful difference between the detectors' false-incident rates.

## All predeclared cutoff points

| Detector | Calibration row target | Actual calibration exceedance | Any-service indications | Injected-service indications | Healthy any-service coincidence | Healthy assigned-service coincidence | False service events | False incidents | Incidents/hour |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| isolation_forest | 0.50% | 8/1620 (0.49%) | 61/81 | 55/81 | 39.10% | 1.38% | 13 | 13 | 6.14 |
| isolation_forest | 1.00% | 16/1620 (0.99%) | 64/81 | 56/81 | 55.36% | 2.64% | 20 | 20 | 9.45 |
| isolation_forest | 2.00% | 32/1620 (1.98%) | 69/81 | 56/81 | 66.98% | 3.48% | 20 | 19 | 8.98 |
| isolation_forest | 5.00% | 81/1620 (5.00%) | 77/81 | 57/81 | 85.28% | 5.32% | 28 | 25 | 11.81 |
| median_iqr | 0.50% | 8/1620 (0.49%) | 25/81 | 19/81 | 7.74% | 0.30% | 3 | 3 | 1.42 |
| median_iqr | 1.00% | 16/1620 (0.99%) | 36/81 | 22/81 | 22.16% | 0.88% | 9 | 9 | 4.25 |
| median_iqr | 2.00% | 32/1620 (1.98%) | 47/81 | 25/81 | 33.20% | 1.34% | 15 | 15 | 7.09 |
| median_iqr | 5.00% | 80/1620 (4.94%) | 66/81 | 31/81 | 53.64% | 3.00% | 31 | 26 | 12.28 |

![Detection versus grouped false incidents](evidence/eadro-local-followup-20261022.svg)

[Exportable SVG](evidence/eadro-local-followup-20261022.svg). All eight points are shown; lines follow increasing calibration budgets. Equal calibration-row budgets do not guarantee equal false-incident rates on evaluation. The plot reports actual rates and does not choose a threshold using this test recording.
Incident counts can decrease as more rows exceed the cutoff: previously separate streaks can join into a single longer streak, and simultaneous confirmations can merge. Therefore the IF curve doubles back slightly between 1% and 2%; this is not a sorting error.

## What is still unavailable or unproven

| Item | Status/reason |
| --- | --- |
| A and B, both detectors and all cutoffs | Unavailable: local-only unknown-unit lane; no compatible verified shared source model |
| Neighbor-inclusive matching | Unavailable: no verified dependency graph |
| 15-minute indication/delay, all points | Unavailable for all 81 fault windows: next fault or recording end before onset +900 seconds |
| Independent healthy-window uncertainty | Unavailable: overlapping samples from one healthy recording |
| Between-recording false-incident uncertainty | Unavailable: one untouched healthy evaluation recording |
| Independent causal recovery trials | Not established: 72/81 windows retain preceding-fault rolling dependencies |

All eight points have 81 eligible five-minute fault windows for both matching definitions. The matched count is not root-cause accuracy: it only checks an alert on the injected service, which can still reflect carry-over or unrelated behavior. These recordings cannot establish production usefulness or generalization to another application.
The baseline retains the original pooled-service scaler and numerical floors. This follow-up does not benchmark a separately fitted per-service statistical baseline. The plotted diagnostic tradeoff favors IF for injected-service indication at these evaluated points. That is not permission to select a winning operating cutoff, retune the representation, or promote a model from this reused test set.

## Can semantics alone unblock shared training?

**Gauge versus counter alone: no.** The current source-fitted scaler is frozen during target inference, so an unknown change applied only to target units is not cancelled. A separate per-system healthy-baseline relative contract could cancel positive constant gains without naming physical units, but it would require target history, compatible quantity/aggregation semantics and scale-aware floor handling. It would change the existing transfer experiment.
See the [code-grounded semantics and units review](shared-model-semantics-review-20261022.md), including the algebra, remaining exporter questions and versioned profile boundary. No shared-admission gate or runtime behavior was relaxed.

## Evidence and reproduction

- [Full diagnostic measurements and exact random-window sample plan](evidence/eadro-local-followup-results-20261022.json); SHA256 `004fc806b2eebf24a13e459b10028526ba9002ca2c84058e3275a4cbd572996d`.
- [Execution and verification evidence](evidence/eadro-local-followup-verification-20261022.json); full source/input/result hashes verified. Actual run: `scratch/eadro-local-fmwakj66`.
- Numeric runtime: Python 3.12.5, NumPy 2.3.2, pandas 2.3.1, scikit-learn 1.8.0. Plot: Matplotlib 3.11.0, visually checked using a PNG rendering.
- The initial follow-up attempt stopped on the protocol document read before metric preparation. The fixed driver reads only that bounded source document during initialization and verifies its exact pin before numeric preparation. No dataset or network read permission was broadened.
- Superseded in-progress test runs were stopped when this initialization changed, so no stale-source pass is claimed. The final full suite passed before the authorized commit.
- Audit guard denied socket construction and hostname access. No network exception, raw log/trace payload, source-data mutation, live collection, fault injection, model promotion or new dependency installation. The guard is not an OS sandbox.
- full: 2114 passed, 5 skipped, 0 failed, 0 errors, 75.75137112% coverage, full_gate_passed=True; `scratch\repo-synthetic-6j14r8op/verification.json`. The focused subset is not a repository coverage-gate pass.
- candidate_pinned_focused: 69 passed, 0 skipped, 0 failed, 0 errors, 11.43760386% coverage, full_gate_passed=False; `scratch\repo-synthetic-2vltxlr8/verification.json`. The focused subset is not a repository coverage-gate pass.

Reproduce numeric measurements with the command in the [original report](eadro-local-results-20261022.md), adding `--followup`. It creates new outputs and refuses to replace them. Render the saved follow-up JSON using `scripts/plot_eadro_followup.py --input scratch/eadro-local-fmwakj66/followup.json --output scratch/eadro-followup-replot.svg` in the existing plotting runtime.

Rollback: leave the offline runner unused and retain evidence. No operational state or existing candidate was changed.

The SVG export was normalized only to remove trailing XML whitespace. No plotted point changed. This source/results checkpoint is committed locally after the final full gate; no remote publishing or runtime promotion is included.
