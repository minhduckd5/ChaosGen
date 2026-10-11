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

Completion evidence is recorded with exact code hashes, test counts and local
commit in `docs/lab-domain-observer-verification.json`. Remaining rollout gates:
runtime transport/projectors, real signatures, catalogue closure, independently
operated metadata, operator cleanup, attestation extension and freeze release.
These are pending; fixture passes do not promote them to ready.

No hosting decision, service exposure, billing, capacity claim or infrastructure
change is made. Recovery depends on retaining evidence and reverting/stopping
local code; real cluster/state recovery remains owner controlled.
