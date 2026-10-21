# Offline comparison runner

The runner compares the shared model, the same model with its alert cutoff
adjusted, and a model trained on the target system. It also runs a simple
median/IQR detector so the more complex model has a fair baseline.

Step 2B is committed as `8d60031`. The revised experiment design was committed
as `13fc7a4` before this runner was implemented. Public-data scoring has not
started. Current tests use fabricated telemetry in the isolated repository
verification harness; they establish code behavior, not detection performance.

## Entry points

- `chaosgen.evaluation.adaptive_benchmark.run_comparison`: accepts reviewed
  `Acquisition` objects, a `Profile` and a `Recipe`. Acquisitions wrap existing
  numeric `AdapterResult` objects; no model deserialization occurs.
- `python -m scripts.run_adaptive_benchmark --help`: describes the CLI. Execution
  requires `--execute`, an explicit `--spec` JSON file, its `--sha256`, and a new
  `--output` path. Output refuses overwrite. This is an explicit offline fitting
  operation, separate from Analyze inference.

The CLI reads declared files beneath the declaration's directory. It does not
scan folders, extract archives, read logs, fetch telemetry, use credentials or
install dependencies. It accepts bounded RCAEval metrics JSON, Eadro wide CSV
and Open5GS labeled numeric CSV through the existing adapters. Each acquisition
in the CLI wraps one numeric file; the Python API also accepts an already
assembled reviewed multi-series result. Neither guesses units or merges files.

## Input declaration

Top-level schema is `adaptive-benchmark-input/2`.

| Field | Required meaning |
| --- | --- |
| `data_classification` | `synthetic` or explicitly `reviewed_testbed_numeric`; human provenance review is required, not automatic certification |
| `review_evidence` | Reference to that review |
| `profile` | Name, ordered canonical value columns, corresponding positive physical floors in their actual units |
| `recipe` | Earlier-history mode by default or explicit retrospective mode; fixed seed 42; max_rows at most 100000; fit/calibration minimum rows at least 12 |
| `acquisitions` | At most 256 explicit reviewed inputs |

Each acquisition supplies `adapter`, relative `path`, `sha256`, `scope` (source,
application, run, aligned half-open start/end), `role`, `time_unit`,
`review_evidence`, `independence_group`, `healthy_support`, and `portions`.
SHA256 binds bytes, not provenance. Collapse duplicate copies and acquisition
aliases before declaring them; hashes and independent group IDs are checked.

`healthy_support` lists certified healthy start/end windows, including the
420-second dependencies before fitting/calibration portions. Each portion has
purpose, window, evidence, and an episode identifier for fault evaluation.
Purposes are source_fit, source_calibration, target_fit, target_calibration,
healthy, fault. Labels are declared independently, never inferred from scores.
A fault window starts at documented onset and ends at the declared observed
follow-up; it does **not** claim that the fault stayed active throughout.
Unlabeled recovery never supplies healthy training or false-alarm denominators.

RCAEval supplies full metric-name mappings to entity and rule. Eadro supplies
entity, timestamp_column, and column-to-rule mappings. Open5GS supplies rule,
all identity_fields, namespace, kind, optional exact entity_bindings, and seconds
as time_unit. Rules use the existing MetricRule fields: signal, unit,
temporality, native_seconds, evidence, meaning, and optional quantile/merge.
Actual public mappings remain unverified until reviewed.

The executable CLI fixture is in `tests/test_adaptive_benchmark.py`,
`test_cli_runs_actual_numeric_adapters_and_never_overwrites`. It creates all
inputs from scratch and runs all six detector/comparison combinations.

## Checks and output

Split and semantic checks finish before fitting. Entire applications are held
out across dataset folders. TrainTicket cannot enter shared preprocessing or
training. Source/local preprocessing uses only its fit portion; B reuses A's
exact detector and preprocessing. IF uses 256 trees, max_samples 256,
contamination auto and one worker. For small fits sklearn reduces effective
max_samples to available rows; the output records that value and actual support.

Both detectors use strict score-greater-than-cutoff comparison at a 2% healthy
exceedance target. Small samples and ties can make the cutoff conservative;
actual exceedance, sample size and 1/n resolution are reported. A small
executable fit is not strong evidence of generalization.

Output binds declarations, input hashes, canonical numeric frame hashes,
semantic contracts, numerical versions, fitting support/exclusions, model IDs,
preprocessing, cutoffs, score rows, UNKNOWN coverage and per-acquisition results.
Alerts require two consecutive valid bins; confirmation is at the second bin's
start plus 60 seconds. Gaps and abstentions break streaks. Healthy evaluation
excludes its first 420 seconds to avoid inheriting unknown preceding activity;
denominators cover the remaining eligible bins. Fault confirmation restarts at
onset and may use observed pre-onset telemetry in its features.

Recall is reported at 5 and 15 minutes with eligible/unavailable episode counts,
delays and descriptive Wilson intervals. Whole acquisitions are also resampled
in a fixed-seed cluster bootstrap; intervals are unavailable with fewer than
two usable acquisitions. These intervals do not establish true independence.
False-event rates include their scoreable entity-hour and total eligible
healthy exposure denominators.

Budgets: 100000 feature rows per acquisition, 250000 total rows, 4000000 projected
cells, at most 100000 selected rows per fit/calibration matrix, 1 MiB declaration,
bounded adapter reads, 64 MiB output. Sampling is deterministic and balanced
across acquisition/entity groups, never selected using scores.

No joblib model is published, candidate replaced or router added. Results are
comparison evidence, not deployable bundles or chaos verdicts. Rollback leaves
the offline runner unused; runtime Analyze and its candidate are unchanged.

## Verification status

Full repository gate: **2,084 passed, 5 skipped, 0 failed/errors**,
**75.60560671622471%** coverage, unchanged 70% requirement, full_gate_passed=true.
Receipt: `scratch/repo-synthetic-ffnf4ae9/verification.json`, SHA256
`1fb1e907752ddd0d2ac90ee90f18f6384127f39e4df969fdc408663956f343ef`.

Candidate-pinned focused run: **85 passed**, 0 failed/errors. NumPy 2.3.2,
pandas 2.3.1, scikit-learn 1.8.0 were read back from the executed CLI fixture.
Receipt: `scratch/repo-synthetic-_clxivlm/verification.json`, SHA256
`894b0c428da861a05fcea2261a92f152d117dbfd2d14251daf98f2f889bf7de1`.
Its exit 1 is the unchanged whole-package coverage requirement on a focused
subset (10.6724%); it is not a second full-gate pass or an assertion failure.

Both final runs pin all 399 current Python files, with zero current mismatches.
All 391 step-1 checkpoint Python files remain unchanged. Runner core coverage
is 93.7330%; split contract coverage is 95.0980%. The full run has 67 warnings,
including five expected small-fit IF max_samples warnings; no dependencies were
changed to silence them. Existing service/process/network integration exclusions
remain five skips. The Python audit harness denies network and real-data access;
it is not an OS sandbox.

There are 27 additional test cases since step 2B. They include cutoff ties,
fault-value independence of all fitted parameters, B/A preprocessing identity,
invalid-role/hash/identity/semantic/purge/support failures before fitting,
later-history admission, source-balanced sampling, event clocks and UNKNOWN,
single-acquisition uncertainty, and successful end-to-end numeric adapter/CLI
execution. The initial 84-case run and partial full run were superseded after
adding the same-acquisition retrospective denial; only final receipts above bind
the corrected source. The superseded partial full run was stopped and retained.

The runner changes remain uncommitted for review. Public-source mapping/label
review and real experiments remain pending. No public payload was opened,
candidate replaced, router built or new lab operation performed in this slice.
