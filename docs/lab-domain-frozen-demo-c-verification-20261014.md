# Frozen DEMO-ONLY scorer (c): offline verification, 14/10/2026

Implemented core arithmetic and a lazy fixture artifact adapter in `chaosgen/ml/lab_domain_frozen_demo.py`, connected to the existing one-shot consumer through synthetic approval schema v2. Code commits: `5ad20ccee421609f7bc7d05eed0b810de0403ef8` and correction `190acb8bd0fff0eb75134c0aabf2de49db289b48`, branch `codex/lab-domain-full-synthetic`. No push.

Documentation/evidence commit **`858ea97853ac051b5ee39558a08081bc498ccac6`** follows the tested code commit. Its complete diff contains only this MD report, its JSON report and `.codex/plans/security-verification.md`; no Python source, tests, fixture driver, dependency or pytest configuration changed. Review of that HEAD found a clean worktree, all **371 source pins matching the passing receipt**, and matching `pytest.ini`. The full suite ran on code `190acb8`, not on the later documentation commit; these claims are kept separate. This clarification changes documentation only and does not rerun or replace the receipt.

Owner confirmed candidate manifest `527b58b50c1d6e603f061c19434b8b7c4e443c87a0ee42a91cddf6d682882c4c` for code only. This turn did not read/re-hash model binaries, scalers or thresholds belonging to that candidate, load/score it, fit it, promote it, call LLM/network/lab/SSH/scheduler or release freeze. All executed artifacts and estimators were newly fabricated. Generic pre-existing synthetic ML tests do not fit this frozen candidate.

## Implemented boundary

- Constructor performs no artifact read; current runtime entry requires the isolated synthetic runner and a generated root beneath its run. The real candidate hash is explicitly denied. Fixture manifest schema is `lab-domain-frozen-demo-fixture/1`, distinct from the owner fitted manifest; adapting official artifacts to typed operator admission remains blocked with (b), not implicitly implemented by this format.
- Quality verdict and immutable mirrored score claim precede artifact loading. Invalid quality and zero eligible bins do not load models. Duplicate/nonfinite/unqualified rows are denied; every scored or abstaining row retains identity. Unseen training UID/missing input yields UNKNOWN, with no fallback/fill.
- Pins bind model-set hash, scaler, feature policy, per-group thresholds, candidate fixture manifest, runtime versions and consumer code closure. All model bytes are verified before the first deserialize. Deserialization consumes those exact in-memory bytes, without reopening paths. Scaler dimensions/columns/denominators are checked first; relative paths, symlinks, duplicate/nonfinite JSON and byte/row limits are enforced.
- Arithmetic reuses the existing frozen backend projection: `score=-IsolationForest.score_samples`, alarm strictly `score>group_threshold`; a tie is negative. KMeans remains optional context. No fit, threshold tuning or registry change occurs in this route.
- Synthetic v1 callbacks stay separate. v2 preserves group thresholds and UNKNOWN rows; A2 must retain its A1 candidate manifest, source/model policy and nonoverlapping support. Partial model/mirror failures burn the claim and prohibit rescoring. Strict certification/scoring admission is unchanged; all outputs remain DEMO-ONLY/synthetic/captured_not_certified and model alarm is not an acceptance criterion.

Hashes bind bytes, not source authenticity. Joblib can execute code: this route admits owner-authored fixture bytes only and is not an untrusted-pickle sandbox. Real artifact load authorization, binary re-hashing/pin review, typed admission, runtime containment and signatures remain separate prerequisites.

## Verification and retained failures

| Run | Outcome | Full gate |
| --- | --- | --- |
| `repo-synthetic-v_h52u4u` | Initial scorer/consumer diagnostics: 42 passed, no failures/errors. Whole-repo coverage only17.48%; exit1 from unchanged70% gate. | False |
| `repo-synthetic-9dmlbchw`, code `5ad20cc` | 1,677 passed, 3 failed, 5 skipped, no errors; coverage74.08%. Three pre-existing deadline fixture cases failed cold startup before marker/effect. | False |
| `repo-synthetic-dncsch0m` | Scorer/consumer/deadline diagnostics after correction: 61 passed, no failures/errors; coverage18.04%, exit1 from unchanged70% gate. | False |
| `repo-synthetic-4loqkj_5`, clean code `190acb8` | **1,681 passed, 5 skipped, 0 failures/errors; coverage74.1049787420034%; 684.29s.** | **True** |

Full receipt SHA256: **a2a3bb09fbab82cdc104155a9fcf92f92832840020692e5701d577e620a50018**. `pytest.ini` SHA256 remains **1406049bba3cb3943979f60d467c9ef1b03b2a9b2d75f2de36a96a5bfa6ada7b**, entire `chaosgen` coverage threshold70. Every Python source pin in the passing receipt was rechecked after completion: zero mismatches. Five skips are service/process/network integration, real export, absent Helm, and two POSIX permission cases on Windows. Existing deprecation warnings remain; no dependencies were downloaded or upgraded.

**Coverage denominator:** 74.10% describes the entire `chaosgen` package, not the scorer module alone. The 17.48%/18.04% diagnostic figures use that same whole-package denominator with focused test selection, so their exit1 does not mean a test assertion failed. Module correctness claims rely on the named fixture cases and their limits; no separate scorer-module coverage percentage is asserted here.

Cold-start correction changes only the fixed fixture driver: install the same `SyntheticBoundary` audit hook directly instead of importing storage/history through the native-lock helper. The parent retains its native-lock guard, and this fixed child never uses native atomic_io locks. Mode allowlist, network/data/process denials, budgets2s/5s, output caps and reap/cleanup assertions are unchanged. Retest receipts show flood0.281s and exit0.297s, hang/tree at their2s/5s budgets with reaped/owned-tree-cleanup true. These are Windows fixture observations, not Linux or lab measurements. Failed run and all diagnostics are retained.

## Owner decisions and remaining gates

The single decision page `docs/lab-domain-bc-owner-decision-20261014.md` now records the actual response: D1 HTTP-only60s/.001–120s, resource/pipeline blocked; D2 independent bucket/inventory still missing; D3 seven raw timestamps span360s while420s bounds age to earliest source clock; D4 660+660 direction unsigned; D5 maxA1+A2 accepted direction; D6 candidate confirmed for offline code; D7 owner leans240s, not signed. At cadence120s, one missed observation yields240s, two yield360s and exceed both240/300. Baseline reconciler default300s is unchanged.

Last authorized task snapshot remains14/10 15:17:10 +07: task Ready, last run13/10 23:04:03/result0, next runnull, PT2M/P14D from29/09 23:06:02. Repetition expired13/10 23:06:02; no scheduler write or further task read in this scorer turn. Accepted coverage is unverified. Extension cannot backfill elapsed gaps.

That task metadata snapshot was taken **after** the repetition expiry. Task metadata is therefore observed, while accepted interval coverage and any later extension remain unverified; this documentation review performs no fresh task read and does not infer the current scheduler state from that earlier snapshot.

(b)/A1 still require independent inventory/status completeness, resource/pipeline clock bounds, final identity/event/coverage contract, runtime metadata and Linux containment, catalogue, attestation continuity and owner signatures/stop Z/named freeze release. Viewer remains deferred. H1–H5/amendments remain unsigned; browser acceptance and D: backup remain owner tasks.

Resilience hypothesis exercised only on fixtures: corrupt a pinned artifact or omit qualified support, and no unqualified score is displayed; once a claim exists, failures cannot cause a second score. Blast radius is generated local evidence and this unpushed branch; rollback is to stop using the isolated adapter and retain its history/evidence. No infrastructure rollback or cleanup-under60s claim follows.

Machine-readable report: `docs/evidence/lab-domain-frozen-demo-c-verification-20261014.json`. Original evidence index at documentation commit858ea97: `scratch/frozen-demo-c-20261014-190acb8/SHA256SUMS.json` (SHA256 `67d7f0a360202bf17bc04cb287b94fc576c36fb60c3f809c9e3fa34ede7033e3`), preserved as that version's snapshot. Clarified documentation index: `scratch/frozen-demo-c-review-20261014/SHA256SUMS.json`; covers current artifacts and all four generated runs, hashing link targets as literals without dereference. Its own SHA256 is reported separately. Neither index substitutes for the full gate receipt or real-source proof.
