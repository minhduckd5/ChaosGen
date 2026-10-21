# Session-1 offline compatibility replay

Date: 2026-10-21. Worktree: `lab-domain-full-synthetic`, base `7383a02` plus the reviewed step-1 changes. **Result: PASS.**

The refactored feature path reproduced all saved session-1 entity/status counts exactly: **66,176 feature rows, 66,102 scoreable, 74 UNKNOWN**. On this actual stored aggregate capture, all feature values/masks and all frozen-model scores also matched an independent copy of the pre-refactor rolling arithmetic exactly.

## Inputs and procedure

- Reused only the explicitly approved numeric aggregate capture from the evidence retest: `scratch/candidate-evidence-retest-20261016/session-1-capture.json`. Its schema rejects raw log streams/non-numeric matrices. Historical documentation records raw log lines excluded.
- Capture SHA256: `c93b96732523f03330c0eb7bf4303ad149e267a2b843d0869ea52e2d74858cc3`.
- Evaluation window: 2026-10-12 12:11 to 2026-10-16 16:27 (+07), with captured support retained during transformation and evaluation rows filtered afterward. No protected feature/holdout partitions were opened.
- Compared against `scratch/candidate-evidence-retest-20261016/session-1-result.json`, SHA256 `9347b8616783af631546b7948d46d6122154d9eeb0d60f788cfdb5637d399740`. This is the later evidence/HTTP retest, whose 74 UNKNOWN rows differ from the original two-session report's 6,088 UNKNOWN rows.
- Original locally trained candidate manifest: `527b58b50c1d6e603f061c19434b8b7c4e443c87a0ee42a91cddf6d682882c4c`. The verified loader checked all referenced artifacts and numerical dependency pins before model loading. All three model hashes match the saved result.
- Used NumPy **2.3.2**, pandas **2.3.1** and the candidate loader's complete dependency checks. Existing environments, model weights, scaler values and thresholds were unchanged.
- Ran current `build_features(..., demo_http_consistency=True)` and a second replay with the old six-bin arithmetic. Exact DataFrame equality passed, including identities, values and masks. Scored both with the unchanged candidate and checked exact score-frame equality.
- Compared every entity/status count against the saved result. Fitting methods were patched to raise; no fallback, fitting, calibration, Advisor invocation, staging or fault execution occurred.

## Exact saved-count comparison

All rows below match the saved retest, including entities with no alarms. UNKNOWN is excluded from the scoreable denominator.

| Entity | ANOMALOUS | BELOW_THRESHOLD | UNKNOWN | Scoreable |
| --- | ---: | ---: | ---: | ---: |
| adservice | 0 | 6,016 | 0 | 6,016 |
| cartservice | 0 | 6,016 | 0 | 6,016 |
| checkoutservice | 0 | 5,992 | 24 | 5,992 |
| currencyservice | 1,645 | 4,371 | 0 | 6,016 |
| emailservice | 75 | 5,917 | 24 | 5,992 |
| frontend | 1,079 | 4,935 | 2 | 6,014 |
| paymentservice | 1,993 | 3,999 | 24 | 5,992 |
| productcatalogservice | 3,320 | 2,696 | 0 | 6,016 |
| recommendationservice | 5,244 | 772 | 0 | 6,016 |
| redis-cart | 0 | 6,016 | 0 | 6,016 |
| shippingservice | 1 | 6,015 | 0 | 6,016 |
| **Total** | **13,357** | **52,745** | **74** | **66,102** |

## Receipt, isolation and limitations

[Replay receipt](evidence/adaptive-session1-parity-20261021.json), SHA256 `3082d755eaa8ae20707a10ccea81ce96101e7ec3481f7309aba6fed59e901916`, records input/model/source hashes, counts, exact-equality assertions, pinned versions and audit denials. The reproducible local harness is `scratch/adaptive-session1-parity-20261021/replay.py`; run from the worktree with:

```powershell
& 'H:\Project\AIO-Chaos-Tool\.venv\Scripts\python.exe' -I -S 'scratch\adaptive-session1-parity-20261021\replay.py'
```

The finite replay took **965.906 seconds**. It reconstructed the capture twice and used the existing per-row scorer twice; this is not a detector throughput benchmark. The harness confines reads to the named approved capture/result/artifacts, Python/dependency libraries and project Python source; writes are confined to its own scratch directory. A Python audit hook denies socket connections/binds and child processes. It recorded blocked bytecode-cache reads (source imports continued) and one blocked socket-bind attempt; no successful socket access was authorized. These are process-level development controls, not OS sandbox evidence.

This establishes compatibility for one stored telemetry capture. The saved historical result provides aggregate counts, not a per-row historical score vector. Exact row-level score equality here is against the independently replayed old arithmetic with the same frozen model; it is not an assertion that an unavailable historical score file was compared.

The capture is observational and not a labelled healthy/fault episode set. Matching its alarms does not establish recall, false-alarm rate, causal correctness, current lab health or source authentication. No API/server/browser or live-target acceptance is claimed.

No application source changed in this verification. All **391 Python source hashes** in the earlier full synthetic-gate receipt still match. Its 1,999-pass/75.04% result remains separate evidence; the full gate was not rerun for documentation and offline replay alone. No runtime or infrastructure rollback is required; preserve the original capture and candidate artifacts.
