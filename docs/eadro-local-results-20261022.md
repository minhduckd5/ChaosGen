# Eadro TrainTicket local comparison — 2026-10-22

Isolation Forest detected more five-minute fault windows than the pooled median/IQR baseline, but also raised more false alerts. This is a measured tradeoff on stored Eadro data, not an overall winner or an answer to shared versus local models.

## Fixed recipe and actual inputs

- [Predeclared protocol](eadro-local-comparison-protocol-20261021.md), committed as `48a3129` before new fault-value inspection/scoring. No outcome-based tuning.
- Eleven accepted acquisitions: two labeled healthy archives and all nine verified fault folders, with 27 matching services each. Total: 2,007,801 stored numeric rows; 81 labeled injections; zero candidate-input exclusions.
- The generic `TT-no-fault.txz` was excluded by the protocol before candidate validation because its separate healthy label was unverified. It is not an additional rejected fault recording.
- Only numeric metric CSVs and experiment-label JSON opened. No raw log/trace member payloads. Selected byte hashes and all acquisition labels: [input manifest](evidence/eadro-local-inputs-20261022.json).
- Fixed headers, clock bounds and exact service aliases passed. Zero malformed cells, duplicates or missing stored seconds. These checks establish internal consistency, not verified physical units or exporter formulas.
- Domain `eadro-tt-2022-native-v1`, lane `local_only_unknown`. Seven opaque exported channels yield 28 rolling values plus 28 quality masks. Masks are excluded from predictors; no unit conversion, counter differentiation or component summing.
- Both detectors pool services under one train-only median/IQR scaler, rather than learning a separate normal range for each service. IF: 256 trees, max_samples 256, seed 42, one worker. Baseline: maximum absolute scaled deviation.
- First labeled healthy archive: 420-second warm-up, 1,800-second fit, 420-second purge, then 3,600-second calibration. Both detectors used 810 valid fitting rows and 1,620 valid calibration rows; no sampling.
- Both strict cutoffs exceeded by 32/1,620 calibration rows (1.9753%), below the same 2% target. No fault data influenced fitting, preprocessing or calibration.
- Second labeled healthy archive: untouched evaluation after its first 420 seconds; 127 minutes per service, 3,429 scoreable service-minute rows, 57.15 service-hours.
- Exact fractional onset is separate from minute bins. Two consecutive, fully post-onset scoreable bins confirm an event at the second bin end; delay subtracts exact onset. Follow-up stops at the next fault or observed recording end.
- Healthy recordings were made after the tested fault recordings. This is retrospective, using a separate healthy acquisition, not earlier history. No filename-derived timezone correction was applied.

## Results

An episode counts as detected when **any service** confirms a sustained anomaly within five minutes. This is system-level anomaly indication, not a match to the injected service or proof of causality.

| Measure | Local Isolation Forest | Local median/IQR baseline |
| --- | ---: | ---: |
| Five-minute detection | 69/81 (85.19%) | 47/81 (58.02%) |
| Descriptive 95% acquisition-bootstrap recall interval | 79.01%–91.36% | 45.68%–70.37% |
| Median delay, detected episodes only | 155.64 seconds | 175.54 seconds |
| False service-alert events on healthy recording | 20 | 15 |
| False events per scoreable service-hour | 0.3500 | 0.2625 |
| Service-alert events per wall-clock hour across 27 services | 9.45 | 7.09 |
| Healthy evaluation row exceedance | 106/3429 (3.09%) | 67/3429 (1.95%) |
| Healthy evaluation coverage | 3429/3429 (100%); 0 UNKNOWN | 3429/3429 (100%); 0 UNKNOWN |
| Fault-window coverage | 23436/23895 (98.08%); 459 UNKNOWN | 23436/23895 (98.08%); 459 UNKNOWN |
| Fifteen-minute recall | Unavailable: 0 eligible, 81 censored | Unavailable: 0 eligible, 81 censored |

Delay medians use different detected subsets; they are not a paired speed comparison. A false event is one confirmed streak per service until the streak breaks. Simultaneous service alerts count separately: wall-clock rates are alert counts across 27 services, not deduplicated incidents.

## All unavailable cells

| Comparison/measure | Isolation Forest | Median/IQR | Reason |
| --- | --- | --- | --- |
| A: shared transfer | Unavailable | Unavailable | Unknown-unit local lane prohibits shared training/transfer; no verified compatible shared source model supplied |
| B: shared model with local cutoff | Unavailable | Unavailable | Same lane prohibition and missing verified shared source model |
| C: 15-minute recall/delay | Unavailable, all 81 episodes | Unavailable, all 81 episodes | Next fault or recording end arrives before exact onset +900 seconds |
| 15-minute recall uncertainty | Unavailable | Unavailable | No eligible 15-minute episodes or usable acquisitions |
| Between-recording false-alert uncertainty | Unavailable | Unavailable | Only one untouched healthy evaluation recording |

Five-minute recall has 81 eligible episodes and zero unavailable episodes for each detector. Local C and its baseline completed. Unavailable cells were not forced into numeric zeroes.

## Per-recording five-minute detections

| Fault recording | Isolation Forest | Median/IQR |
| --- | ---: | ---: |
| TT.2022-04-17T212101D2022-04-17T230842 | 8/9 | 7/9 |
| TT.2022-04-18T102520D2022-04-18T121301 | 7/9 | 8/9 |
| TT.2022-04-18T121515D2022-04-18T140256 | 7/9 | 7/9 |
| TT.2022-04-18T150729D2022-04-18T165511 | 8/9 | 4/9 |
| TT.2022-04-18T165807D2022-04-18T184548 | 9/9 | 3/9 |
| TT.2022-04-18T184759D2022-04-18T203539 | 9/9 | 5/9 |
| TT.2022-04-18T203805D2022-04-18T222547 | 7/9 | 5/9 |
| TT.2022-04-18T222801D2022-04-19T001541 | 7/9 | 3/9 |
| TT.2022-04-19T001753D2022-04-19T020534 | 7/9 | 5/9 |

## Interpretation and limits

- IF detected 22 more labeled windows, while producing five more false service-alert events on the untouched healthy recording. False-alert load is material; these results do not justify model promotion or routing yet.
- Seventy-two of 81 windows have rolling dependencies overlapping the preceding fault. These are not 81 clean independent trials. A later indication can reflect a previous fault or an unrelated anomaly.
- Bootstrap intervals resample nine whole fault recordings (1,000 replicates, seed 42). Recording boundaries do not prove independent resets. The raw `independent_acquisitions=10` field counts evaluated groups including the one healthy recording; it does not establish independence. Recall intervals use nine fault groups.
- The pooled scaler can have zero/tiny IQR, making its fixed numerical guard important. Baseline cutoff: 729660.1931255226 scaled-score units; IF cutoff: 0.6178725507034979. These raw scores have different meanings and must not be compared. No floor, feature, scaler or cutoff recipe was changed after scoring.
- Results do not establish root cause, customer impact, capacity saturation, production readiness or cross-system transfer. Unknown units still block transfer; one shared model versus many remains unanswered.
- Next review should choose verified shared-source units/support for A/B or a separately predeclared development experiment on pooled-service baseline behavior. Retuning against these final faults cannot be presented as the same held-out test.

## Verification and execution evidence

- Full synthetic gate: 2,100 passed, 5 skipped, zero failures/errors, 75.68660613% coverage; full gate passed before the serialization-only correction. Receipt: `scratch\repo-synthetic-rnvhxkw4/verification.json`.
- Candidate-pinned focused checks: 56 passed, zero failures/errors/skips. Its subset coverage exit1 is expected, not a full-gate pass. Receipt: `scratch\repo-synthetic-x06i0ljj/verification.json`.
- The final focused receipt pins all 402 current Python sources. The earlier full-gate receipt matches 400; only the offline JSON writer and its test changed afterward. A duplicate full rerun was stopped as unnecessary for that serialization-only delta; no second full pass is claimed. Existing frozen-candidate inference and canonical physical representation were not changed.
- Runtime: Python 3.12.5; NumPy 2.3.2; pandas 2.3.1; scikit-learn 1.8.0.
- First run `scratch/eadro-local-1h4wvy05` exposed Windows newline translation: receipt hashes described LF-serialized JSON, not file bytes. Preserved as diagnostic evidence. The writer now writes exact bytes and has a disk-hash/no-overwrite regression test. After re-verification, the unchanged recipe was replayed; all parsed scoring results exactly match the first run, including every row score and event. The parsed input manifests also match; only the manifest file-byte hash metadata differs because JSON key order can vary. No metric or parameter changed.
- Audit guard blocked `socket.__new__` and `socket.gethostname`; execution completed without granting network access. No call stacks were recorded, so no specific caller is asserted. This is a Python audit guard, not an OS sandbox.
- [Curated machine-readable result and verification](evidence/eadro-local-verification-20261022.json) retains declarations, all A/B/C outcomes, portion metrics and event counts. Row-level scores and individual event lists remain in the full JSON under scratch.
- Full result: `scratch\eadro-local-sj9kh3ri/results.json` (21,719,300 bytes), SHA256 `f088f485434170ecf28eb7af2300ff78ef43800ef8085e8190e56af8b1aa243a`.
- Prepared-input manifest SHA256 `10c129efd95474619fae344d3e3e03142463d4efdc48d469d7dfdb2796702e1e`; the copy under docs/evidence is byte-identical.
- No source-data changes, model promotion, live lab access, fault injection, dependency installation or runtime rollout. This was the original precommit checkpoint; the [follow-up report](eadro-local-followup-results-20261022.md) records stricter measurements and the final full-suite requirement.

Rollback: stop using the offline driver and retain the evidence. No service, existing model, database or infrastructure state was changed.

## Reproduce in the existing pinned runtime

Each invocation creates a fresh output directory and repeats the same fixed recipe. It requires the same approved local numeric input paths and existing dependencies; it installs nothing.

```powershell
& "H:\Project\AIO-Chaos-Tool\.venv\Scripts\python.exe" -I -S scripts/run_eadro_local_benchmark.py `
  --dependencies "C:\Users\A\.codex\worktrees\lab-domain-full-synthetic\AIO-Chaos-Tool\scratch\candidate-runtime-20261016\site-packages" `
  --dependencies "H:\Project\AIO-Chaos-Tool\.venv\Lib\site-packages" `
  --dependencies "C:\Users\A\AppData\Roaming\Python\Python312\site-packages" `
  --data-root "H:\Project\AIO-Chaos-Tool\data\public-datasets\Traces, Metrics, and Logs for Anomaly Detection and Root Cause Localization in Microservices\TT Dataset" `
  --execute
```

Working directory: `C:\Users\A\.codex\worktrees\lab-domain-full-synthetic\AIO-Chaos-Tool`.
