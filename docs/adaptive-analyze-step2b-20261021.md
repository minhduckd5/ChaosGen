# Adaptive Analyze step 2B: numeric adapters and application split contracts

Date: 2026-10-21. Implementation worktree: `lab-domain-full-synthetic`. Approved step-1 rollback checkpoint: **`da211bb`**. New step-2B source changes are left for review; no evaluation runner, fitting, calibration execution, router or live operation is included.

## Delivered code

- [Numeric adapters](../chaosgen/evaluation/public_metric_adapters.py): separate entry points `adapt_rcaeval`, `adapt_eadro_csv` and `adapt_open5gs_csv`; common bounded numeric normalization and canonical 88-column output. Each entry point requires an explicit input SHA256, source/application/acquisition identity and reviewed signal rules. No automatic directory search, archive extraction, log reader, guessed units or generic 112-column path.
- [Split/history contract](../chaosgen/evaluation/public_split_contract.py): whole-application assignment validation, duplicate-acquisition isolation and pure planning of disjoint healthy-history portions. It never reads or scores data and never fits a model.
- [Eadro metadata inventory command](../scripts/inventory_eadro_metadata.py): filenames, sizes and explicitly labelled filename durations only. It does not open archive members, numeric values, label JSON, logs or traces.
- Synthetic tests in `tests/test_public_metric_adapters.py` and `tests/test_public_split_contract.py` exercise the three formats and their failure/quality boundaries. No actual public telemetry or historical model binaries were used in these tests.

Before allocating normalized arrays, enforce both a global **series × window-bin** cap (100,000 by default) and the existing total-point limit. Wide CSVs also have a cell cap (1,000,000), a 128-column ceiling and a point-product check before column expansion. These combine with the 32 MiB input byte cap, 250,000-point cap and 10,000-series cap. Budget failures stop explicitly; no statistical sampling or truncation conceals the failure.

### RCAEval reuse decision

The older `chaosgen/evaluation/rcaeval_adapter.py` recognizes service/suffix pair-list metrics, but its public entry point also reads raw logs and explicitly reports metric units/fault labels unverified. Its suffix allowlist is not proof that `workload` is a counter, `cpu` is cores, `mem` is bytes, or `error` is a ratio. Reusing that entry point would violate this slice's numeric-only boundary.

The new entry point preserves the documented `metrics.json` timestamp/value pair-list format and requires exact full-series mappings to `Entity` plus `MetricRule`. It does not import or call the old adapter, infer identity by suffix stripping, open `logs.csv`/`inject_time.txt`, or reinterpret unknown series. Unmapped series are reported. No local RCAEval payload was opened to guess missing semantics. The old adapter remains unchanged for its existing callers.

## Eadro availability: what is established

[Complete listing of 302 files and sizes](evidence/eadro-metadata-availability-20261021.json). **Payload reads: 0; archive-member reads: 0.** There are nine fault-acquisition directories for TrainTicket and four for SocialNetwork, with metric CSV files present. Both applications have non-empty archives under their publisher-named `no fault` folders.

| Application | Healthy archive filename | Bytes | Duration encoded in filename |
| --- | --- | ---: | --- |
| TrainTicket | `TT-no-fault.txz` | 2,378,304 | Not encoded |
| TrainTicket | `TT.2022-04-21T105158D2022-04-21T130705.tar.xz` | 2,392,588 | 2 h 15 min 7 s |
| TrainTicket | `TT.2022-04-21T153246D2022-04-21T174753.tar.xz` | 2,392,760 | 2 h 15 min 7 s |
| SocialNetwork | `SN.2022-04-20T182405D2022-04-20T184806.tar.xz` | 7,362,264 | 24 min 1 s |
| SocialNetwork | `SN.2022-04-21T105249D2022-04-21T111651.tar.xz` | 8,399,184 | 24 min 2 s |
| SocialNetwork | `SN.2022-04-21T153302D2022-04-21T155703.tar.xz` | 7,418,276 | 24 min 1 s |

The named TT archives encode about **4.50 hours** in total; the generic archive adds an unknown range. SN names encode about **1.20 hours**, distributed across three separate acquisitions. None of these names proves actual sample coverage, timezone, independence, absence of faults or continuity. Directory location is publisher metadata, not a healthy-data certificate.

The [original Eadro paper, section V-A](https://zbchern.github.io/papers/icse23c.pdf) documents seven fault-free TT hours and 1.2 SN hours. **Seven TT hours cannot be confirmed from this listing.** In addition, the named healthy archives are dated April 20–21, whereas the listed fault acquisitions are dated April 17–19. They cannot silently become early healthy history for those earlier fault episodes. The generic TT archive's chronology is unresolved.

Consequently Eadro remains in the approved first adapter batch, but its actual calibration/local-fit experiments are **UNAVAILABLE_UNVERIFIED_SUPPORT** until approved numeric/label metadata establishes healthy coverage and the required chronology. Adapter correctness is tested with synthetic files. This work neither extracts the archives nor weakens the split rules to make an experiment available.

## Explicit 60-second aggregation

All bins are UTC-aligned, left-closed/right-open and labelled by their start. A bin becomes available at **start + 60 seconds**; a future evaluator must not report detection before that time. The caller supplies actual timestamp units; offset-free ISO timestamps and guessed scales are rejected. Original observed timestamps remain the evidence; inserted empty grid positions represent missingness, not synthetic observations.

| Input kind | All three adapters | Compatibility/quality rules |
| --- | --- | --- |
| Gauge | Arithmetic mean of a complete declared native grid within the bin, after physical-unit conversion | Require all expected native observations; missing, malformed, negative quantities, error/availability ratios outside [0,1] or conversion overflow make the bin missing. Saturation above 1 remains an observed over-capacity value. No fill/interpolation. Valid zero survives. |
| Cumulative counter | Difference consecutive values over actual elapsed time, then average the complete native rate grid | Exactly the declared native cadence required; a reset, missing endpoint or gap invalidates that interval/bin. First interval needs a preceding observation; no reset correction or extrapolation. CPU seconds become cores; byte counters become bytes/s; request counters become requests/s. |
| Reported quantile | Maximum of the source's reported percentile values within a complete bin | Preserve the percentile in the semantic contract: max-of-p90 is not request p90 or p95. Never sum/average reported percentiles across source series. A future common request profile must match these semantics or omit the incompatible signal. |
| Multiple component series | Reject by default; explicit sum only for additive resource/rate quantities | Every member must be present; no partial sums masquerading as complete load. Ratios and quantiles cannot be summed. Retain source identity and the declared aggregation in provenance. |

Eadro and RCAEval receive no inferred unit defaults: percent CPU cannot become cores without an independently established capacity mapping. A supported physical-unit conversion is not verification that a particular local column has that unit. Source evidence, native cadence, temporality and exact meaning must accompany each rule. Known physical units include cores, bytes, bytes/s, requests/s, ratios and seconds; unknown units fail closed.

Open5GS uses the documented timestamp/value/label CSV layout and seconds timestamps. Every label must be retained in the declared source identity. Optional exact reviewed entity bindings can join resource/request series to the same NF; the full original label identity remains in the report, and collisions require explicit additive semantics or rejection. There is no automatic pod-to-service mapping. Auxiliary observability-stack metrics and the publisher's known over-counted/nonfunctional Open5GS indicators are rejected.

Raw bins feed the existing six-bin/minimum-three canonical rolling kernel with reset-on-missing. Outputs preserve all 44 values and 44 missingness masks. Required-input projection returns value columns and per-row SCOREABLE/UNKNOWN quality; masks never become predictors. Source/run/application identity remains outside predictor columns. No compatible profile remains a future router decision, never a zero-fill or refitting fallback.

Logical compatibility includes canonical units, quantity meaning, source quantile, bin aggregation and component aggregation. Input hashes, documentation references and native scrape cadence stay in provenance so identical logical projections can transfer between sources without treating provenance strings as feature meanings. These contracts do not certify that models transfer.

## Predeclared split design

| Role | Entire applications | Source handling |
| --- | --- | --- |
| Shared source training and source-only calibration | Online Boutique, TrainTicket | All copies across RCAEval/Eadro and any later allowed source share the application role. Only documented healthy fitting/calibration portions are usable. The lab's Online Boutique reference is not a new application. |
| Development validation / preference selection | Sock Shop | Keep the entire application out of shared source fitting. No threshold/preference tuning on final-target results. |
| Final unseen-application targets | **Open5GS, SocialNetwork** | Neither application enters shared source fitting or development preference selection. Their target adaptation histories belong only to predeclared experiments B/C. |
| Existing reserved sources | GAIA, TrainTicketTrace | Remain unopened and outside this batch; no reassignment of their whole-source holdout payloads. |

All acquisition copies with the same application/run or identical acquisition content hash must share a role. Different dataset folder names do not create independent systems. Distinct Open5GS canonical/rerun/fault rebuilds remain distinct acquisition groups within one held-out application.

Three experiments retain their original meanings: A uses source-frozen preprocessing/model/threshold without a target baseline; B changes only the shared-model threshold using earlier verified healthy target data; C creates a separate target-local bundle from an earlier healthy fit portion and calibrates on a later separate healthy portion. The same untouched later evaluation applies. Target fitting in C does not make the target eligible for shared source training.

The metadata-only history planner proposes **30 minutes fitting** and **60 minutes threshold calibration**, independently for each target/entity with verified support. These are declared initial support requirements, not measured data availability or guarantees for a 2% operating target. Start after a **420-second warm-up** and purge at least **420 seconds** between fitting, calibration and evaluation. The conservative purge covers six 60-second bins plus the longest allowed 60-second counter-reference interval. Adapter reports record their own exact horizon (360 s for gauges/quantiles, 360 s + native interval for counters). Native/future contract changes require revisiting the purge, not silently shortening it.

The fitting/calibration durations are configurable defaults for review before runner implementation, not an assertion that every documented healthy acquisition can support them. Any chosen recipe must be frozen before final-target scoring; do not shorten dependency purges or retune durations using detection outcomes.

PLANNED history partitions still require actual complete valid-row counts, healthy-label provenance and duplicate checks in the future runner. Unverified, late, missing or short healthy support returns UNAVAILABLE. In particular:

- Open5GS's documented 600-second pre phase cannot satisfy these calibration/local-fit portions. Its 300-second fault plus 300-second recovery follow-up also cannot support a 900-second secondary recall window. Its transfer experiment remains a candidate pending actual numeric mappings and episode labels.
- Eadro's archived healthy coverage/clock and earlier-than-evaluation relation are unverified; no experiment is made available from filenames alone.
- The lab remains the frozen transformation/model reference. The quoted 61.57-hour healthy baseline may support false-alarm evaluation only with its actual approved healthy provenance and later reserved evaluation portions. No new lab files are opened here; there are no labelled fault episodes for recall, and below-threshold model scores are not healthy labels.

## Socket diagnostic and deferred performance work

A source-only import diagnostic reproduced the blocked `socket.bind` while importing `chaosgen.ingestion.lab_domain_bundle`. The stack resolves to `urllib3.util.connection._has_ipv6`, invoked at import to probe binding on IPv6 loopback. Its exception handler catches the audit denial. This was not a lab query or an Advisor request. The original parity receipt did not save its stack, so the new trace establishes a reproduction of that event, not a recovered historical stack.

The local diagnostic is `scratch/adaptive-step2b-20261021/trace_imports.py`; [saved reproduction trace](evidence/adaptive-import-bind-trace-20261021.json). No capture, model binary or operator configuration was read, and the bind remained denied. No runtime guard or library was relaxed/modified.

Performance follow-up is deferred: the existing candidate already batches Isolation Forest inference once per group. Per-row input qualification and result assembly remain in Python/pandas loops. Profile and vectorize those loops later, preserving exact feature/score/count parity. The 966-second double replay is not a deployment throughput measurement.

## Verification and review boundary

The final focused adapter/split run passed **58 tests, 0 failures/errors**, using fabricated numeric files in the candidate-pinned NumPy 2.3.2/pandas 2.3.1 runtime. Its whole-package coverage is intentionally below the unchanged 70% full-suite gate; it is a diagnostic run, not a full-gate pass. Receipt: `scratch/repo-synthetic-l4q3m6lh/verification.json`.

The final full repository synthetic gate passed **2,057 tests, 5 skipped, 0 failures/errors**, coverage **75.3268%**, above the unchanged 70% threshold; `full_gate_passed=true`. Receipt: `scratch/repo-synthetic-k0zvzqot/verification.json`, SHA256 `0327f9756bbf0cdad09824abe9d9e29e0938923ea5245acaf2eb1005e52637f0`. All **396 Python source hashes** match the final receipt; the original **391 checkpoint Python files remain unchanged**. The final module coverages are 97.57% for numeric adapters and 98.15% for split planning. `git diff --check` passed.

[Compact verification receipt](evidence/adaptive-step2b-verification-20261021.json) binds these results, new source files, metadata listing and import trace. Earlier diagnostic runs and the earlier full run before the allocation/ratio corrections remain retained; they are not substituted for this final gate. No public dataset payload or new lab telemetry was used to validate adapters in this step. Correctness on fixtures is not validated dataset readiness or benchmark accuracy.

Stop for adapter/split-contract review before implementing the evaluation runner, fitting/calibration experiments or routing. The step-1 checkpoint is `da211bb`; step-2B additions are isolated files and plan/report updates. Rollback removes/reverts only those additions while keeping the checkpoint, original datasets, captures and frozen artifacts. There is no infrastructure or data-store rollback.
