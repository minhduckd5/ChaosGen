# Adaptive Analyze — step 1 checkpoint

Date: 2026-10-20. Worktree: `lab-domain-full-synthetic`; base `7383a02`.

## Implemented

- Removed statistical row rejection; generic detection retains finite spikes and observed zeros. Malformed generic samples raise an explicit feature-quality error.
- Selected-model inference, shared/CLI helpers, verdict alignment and timelines never refit. Optional KMeans context is fitted only during explicit training; unavailable context does not trigger training during scoring. Missing selected API models return 422.
- Added the canonical 88-column contract, source-scoped identity, reversible entity/service index adapter and required-input projection with per-row SCOREABLE/UNKNOWN outcomes. Masks remain quality metadata, not predictors.
- Versioned the corpus contract as `entity-corpus-v2/3`: six-bin support, explicit counter semantics, reset/gap handling and recorded window/unit/projection compatibility. Changed contracts are rejected even when predictor names match.
- Reused the frozen lab rolling arithmetic through the shared kernel, retaining its existing missingness policy. Exact synthetic feature and score replay matches an independent copy of the pre-refactor arithmetic.

The legacy 112-column path remains for compatibility; migration into adaptive Analyze belongs to later steps. No saved model or threshold was changed.

## Verification

- Full repository synthetic gate: **1,999 passed, 5 skipped, 0 failed/errors**, coverage **75.0361%**, above the unchanged 70% threshold; `full_gate_passed=true`.
- Receipt: [full gate](../scratch/repo-synthetic-ezzsolwp/verification.json). All 16 changed/new Python source hashes were checked against the receipt.
- Candidate-pinned numerical runtime (NumPy 2.3.2, pandas 2.3.1): **21 new tests passed**, including exact synthetic source-elapsed feature/score replay. [Diagnostic receipt](../scratch/repo-synthetic-zh4d15oe/verification.json). This subset intentionally does not satisfy repository coverage and is not a second full gate.
- `git diff --check` passed. Tests used fabricated telemetry/estimators and generated temporary artifacts; no historical model binaries, protected holdouts, live telemetry or faults were used. Synthetic parity does not establish real fault recall.

## Review boundary

### Approved offline addition — 2026-10-21

User approved step 1 and requested replay of the saved session-1 numeric aggregate capture. [The completed replay](adaptive-session1-parity-20261021.md) passes: **66,176 rows, 66,102 scoreable, 74 UNKNOWN**, with every saved entity/status count matching, including **5,244 recommendationservice** and **3,320 productcatalogservice** alarms. On this stored telemetry, all feature values/masks and scores also match the independently replayed old arithmetic exactly in the pinned runtime. No fitting, new collection or protected partition reads occurred. This extends compatibility evidence beyond synthetic inputs; it does not establish detection accuracy.

[Step 2A inventory](adaptive-analyze-dataset-inventory-20261021.md) now covers all 12 sources using metadata/documentation only. Stop before new adapters or the evaluation runner pending source-selection review.

The saved plan now includes a predeclared 15-minute secondary recall window and a decision point after the experiments: retain thin shared-model/calibration routing when local fits do not demonstrate a useful validation benefit. Consecutive-bin false alarms must be measured, not inferred from independent-bin assumptions.

Step 1 is approved. New adaptive dataset adapters, the evaluation runner, benchmark training and adaptive routing have not started. The older RCAEval certification adapter already exists and was not run or changed by this work.
