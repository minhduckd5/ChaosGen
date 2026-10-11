# Offline lab-domain implementation verification

Scope: observer/projector, subsequently authorized NAR/consumer/audit, static
synthetic Advisor and immutable replay viewer on an unpushed local branch.
Owner: Codex for code and isolated fixtures; project owner for all live operator
identities, real metadata, approvals, scheduler and fault cleanup.

Data provenance: tests fabricate Kubernetes, VM and telemetry metadata and use
temporary mirrors. They do not read lab/holdout/historical data or secret files.
No dependency acquisition, LLM or live service access is permitted. Trust
boundaries are hash-bound input documents, injected transport, projector, closed
observation envelope and immutable mirrors. No production role is granted.

| Case | Expected result | Actual result / evidence | Severity / remediation |
| --- | --- | --- | --- |
| OBS-01 unsigned/missing/expired/rebound fixture approval | No dispatch/write | Target tests exercised refusal | High; observer validates before acquisition |
| OBS-02 unknown fields, annotations, env and broad flags | Reject closed inputs; discard unapproved projected fields | Fabricated marker absent from result/failure bytes | High; projectors tested; live source-side policy pending |
| OBS-03 UID/owner/container/config/image/limits or read-pass drift | No observation success; retain sanitized failure | Target negative tests exercised | High; fail closed, no retry |
| OBS-04 timeout/byte/read-count budget | Abort once, immutable claim prevents reacquisition | Target budget/timeout tests exercised | High; transport-enforced hard live deadline pending |
| OBS-05 raw receipt tamper / copied BEFORE as AFTER | Reject; AFTER reacquires independently | Target tests exercised separate receipt sets | High; bound envelope and receipt hashes |
| OBS-06 network/process/secret/data access in fixtures | Deny and retain isolated test output | Audit guard deny probes and synthetic suite | High; Python audit boundary only, no OS isolation claim |
| OBS-07 POST/config/list/watch/arbitrary shell | Unrepresentable in admitted request plan | Closed request planner and negative selector/kind tests | High; client allowlist is not source ACL evidence |
| NAR-01 typed/config signature/version/ancestry drift | Refuse capture/seal/transform; no synthetic numeric zero | Typed positive capture/seal and negative contract tests | High; live authentication pending |
| NAR-02..04 stale clocks/whole-series absence/raw histogram drift | Reject independently of model outcome | Synthetic counters, gauges, missing series and bucket offsets | High; independent live clocks pending |
| NAR-05..07 invalid raw rolling support/reset/epoch drift | Mark UNKNOWN; reject invalid bundle before scores | Zero-traffic, NaN, gaps, resets and restart regression cases | High; quality consumer gate |
| NAR-08a type/temporality mismatch | Refuse admission | Unsupported and role-inconsistent synthetic descriptors | High; runtime type review pending |
| DEMO-01 missing/rebound approval/model/threshold | No callback or score claim | Synthetic negative admission cases | High; real signer/model adapter absent |
| DEMO-02 silent scorer/crash/repeated attempt | Keep silent curve; burn claim on crash; deny rescore | Synthetic callback and immutable mirror cases | High; never accept based on alarm |
| DEMO-03 retry after scores/ambiguous cause/unsafe cleanup/A3 | Deny | Synthetic retry matrix | High; operator cause/cleanup evidence pending |
| DEMO-04 A2 policy drift or reuse across roots | Frozen new window; globally consume retry once at A1 mirrors | Synthetic isolated attempt-controller regression | High; no capture/fault authority |
| UI-01 queue/card/audit labels and execution denial | Exact synthetic/bypass scope survives rendering and JSON | Local Node state/DTO/synthetic DOM assertions passed | High; no backend authority exists |
| UI-02 wrong ID/action/conflicting final decision | Deny; repeated identical actions idempotent | Local Node state assertions passed | Medium; bounded one-row queue/two-event audit |
| UI-03 network/external asset/storage/HTML injection | No dispatch; closed static source/CSP | Local denial counters and static checks passed | High; actual browser security behavior not tested |
| UI-04 browser label visibility/focus/responsiveness/export | Verify in actual browser | BLOCKED: Browser Use disallows file protocol; no workaround attempted | Medium; human browser review pending, viewer not started |

Completion evidence is recorded with exact code hashes, test counts and local
commit in `docs/lab-domain-observer-verification.json`. Remaining rollout gates:
runtime transport/projectors, real signatures, catalogue closure, independently
operated metadata, operator cleanup, attestation extension and freeze release.
These are pending; fixture passes do not promote them to ready.

No hosting decision, service exposure, billing, capacity claim or infrastructure
change is made. Recovery depends on retaining evidence and reverting/stopping
local code; real cluster/state recovery remains owner controlled.

## Repository-wide synthetic gate

Scope extension is local source/tests in `codex/lab-domain-full-synthetic` only.
No real data, lab probes, dependency acquisition or live privileges are admitted.
The full runner and negative boundary tests are tracked, not hidden in scratch.
Fresh run evidence retains failures; final results must be read from that run's
`verification.json`, coverage JSON, JUnit and output plus external commit binding.

| Case | Expected result | Evidence / status | Severity / owner |
| --- | --- | --- | --- |
| SYN-01 socket/DNS and arbitrary child | Deny before dispatch | `test_repository_synthetic_boundary.py`; final full gate pending | High; Codex offline harness |
| SYN-02 unknown export/secret/SQLite/rename/write escape | Deny outside generated run | Negative fixture cases; no real target used | High; Codex offline harness |
| SYN-03 copied export/journal dependence | Generate invented records instead | `synthetic_fixtures.py`, fixture-only conftest mapping | High; Codex tests |
| SYN-04 runtime tool autodetection | Exact kubectl/Docker version probes report absent fixture, never launch | Explicit process fixture; all other real calls denied | High; Codex tests |
| SYN-05 killed Windows lock owner | Real owned child is guarded, killed, reaped; lock can be reacquired | Existing owner-death regression retained; final gate pending | High; Codex local verification |
| SYN-06 source closure and coverage | Entire chaosgen, unchanged 70% minimum, all skips declared | Final clean-commit receipt required; subsets are insufficient | High; Codex verification |
| SYN-07 native bypass / browser / live semantics | Do not claim OS isolation, browser acceptance or source proof | Python audit limitation documented; owner browser/live review pending | High; project operator |

The first full diagnostic run retained 1203 passed, 147 failed, 113 errors,
5 skipped and 60.3722% coverage; it failed the gate. It exposed external-tool
startup probes, untracked scenario source dependencies, copied export/journal
reads and writes to fixed paths. Those are remediated at the fixture boundary,
without allowing real operations or changing production lock behavior. Re-test
evidence must establish the final result; this paragraph is not a pass claim.

Package 5b remains the proposal in `docs/lab-domain-observer-5b-plan.md`.
Its signed identity/source-side projection/deadline acceptance is pending;
this synthetic gate grants no deployment, collection, scheduler or injection power.
