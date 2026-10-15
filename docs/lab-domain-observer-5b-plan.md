> Snapshot/protocol cũ: yêu cầu ký, custody, amendment và freeze trong tài liệu này đã được user bỏ khỏi demo15/10. Dùng [plan hiện hành](demo-working-plan.md); giữ tài liệu này để tra cứu implementation/test lịch sử, không làm checklist bắt buộc cho demo.

# Package 5b: operator-owned read transport (proposal, not implementation)

Status: draft; implementation and real operation are not authorized by this document.
Freeze, unsigned amendments and H1–H5 remain unchanged. A1 is the official home
session; cleanup Z and recommendationservice on worker .211 remain design choices,
not permission to inject. Replay viewer is deferred until after 5b.

## Context and trust boundary

Package 5 at `39f7580` is a fixture observer: `admit` rejects non-fixture
registrations. `observe_fixture` checks elapsed time after a callback returns;
it cannot interrupt a hung callback. Hashes, `owner_confirmed=true` and invented
fixture approvals do not authenticate a real operator or prove live configuration.
No current code reads the cluster or .220.

The eventual operator process, outside the AI environment, holds its own narrowly
scoped credentials. Raw Kubernetes objects, Docker inspect output, configuration
contents and HTTP responses stay on that side. Only a reviewed, bounded projection
and signed receipt may cross into the evidence consumer. The AI does not inspect
kubeconfig, private keys, environment secrets, Docker socket output or real logs.
Real collection requires its own authorization and an approved sanitized-data
contract. Permission to read does not grant permission to deploy the projector.

Dependencies are K3s API availability, named object identities, Prometheus/Loki
metadata endpoints on .220, the VM container runtime, operator public-key trust,
trusted clock/expiry checks and two explicit output destinations. No application
database, model inference, LLM, remote write, scheduler or loadgenerator is used.

## Proposed files and offline acceptance cases

| Proposed file | Responsibility | Required synthetic cases | Engineer hours |
| --- | --- | --- | --- |
| `chaosgen/ingestion/lab_domain_read_policy.py` | Closed GET inventory; exact host/port/path/resource binding; no credential discovery | Reject POST, config endpoint, redirects, arbitrary selectors, host/path escape and extra fields | 3–5 |
| `scripts/project_lab_domain_metadata.py` | Operator-side raw-to-projection CLI; reuse reviewed projector; no raw retention | Secret canaries excluded from output/errors; oversized/warning/duplicate data rejected; deterministic canonical projection | 4–6 |
| `chaosgen/ingestion/lab_domain_read_transport.py` | Fixed kubectl argv and HTTP GET adapter; process boundary and streamed byte limits | Fake process/HTTP objects; deny shell, redirects/proxies and extra verbs; stalled reads, floods, cancellation and orphan cleanup | 5–8 |
| `chaosgen/ingestion/lab_domain_operator_auth.py` | Public-key verification of exact approval envelope and signed receipts | Tamper, unknown key, expired/not-yet-valid approval, reused challenge, wrong run/phase/code/outputs; never accept boolean as identity | 4–7 |
| `scripts/read_lab_vm_metadata.py` | Operator-owned fixed named-container reader on .220 | Reject arbitrary commands/names and symlink/config substitution; emit digest/config hash only; no inspect/config dump | 3–5 |
| `scripts/observe_lab_domain_source.py` and `chaosgen/ingestion/lab_domain_observer.py` | Separate future read mode, hard deadlines, immutable claims and provenance | Fixture mode unchanged; approval required; two-pass identity drift, output mismatch, clock failure and failed claims remain rejected | 4–6 |
| `tests/test_lab_domain_read_policy.py`, `tests/test_lab_domain_read_transport.py`, `tests/test_lab_domain_operator_auth.py`, `tests/test_lab_vm_metadata.py`, existing observer tests | Reusable fixture-only integration and security cases | Full synthetic Python gate, unchanged coverage minimum 70%, no live probes | 4–7 |

Total planning estimate: 27–44 engineer hours, including offline review/tests;
not a calendar promise. Live acceptance, operator setup, catalogue closure and
environment-specific deployment review are excluded. Tasks may share fixtures,
but this range does not assume parallel workers or new dependencies.

## Read inventory and identity

Kubernetes uses named GETs for the namespace anchor and the registered Deployment,
ReplicaSet and Pod. Prefer fixed `kubectl --context` plus exact REST path, pinned
executable identity and request deadline. No list/watch/exec/logs/secrets or shell.
Named-resource RBAC uses `get` and resourceNames; namespace GET requires separate
minimal cluster-scoped permission. Context and server identity are registered by
the operator without transferring kubeconfig. Refuse kubectl credential exec
plugins unless separately reviewed and pinned; they expand the process boundary.

HTTP inventory is the existing exact Prometheus series/buildinfo/flags and Loki
series plan. Flags output contains only the three boolean keys currently in the
projector; `/api/v1/status/config`, `web.config`, lifecycle/admin actions, sample
queries, remote write and all POSTs are excluded. Allowlisted series labels must
be reviewed for sensitivity before operation. HTTP permission is method/path
specific; the existing IP ingress guard does not enforce this.

Disable ambient proxies, redirects, cookies and credential auto-discovery.
Bind authority, port and resolved destination; reject DNS/authority changes and
unregistered endpoints. Existing lab HTTP does not provide TLS identity: document
this limitation, then approve an operator-owned pinned tunnel or other authenticated
path if needed. No network hardening/change is implied by this plan.

The VM reader has a versioned, fixed command interface for the registered container.
It extracts the immutable image identity and hashes the registered mounted config
locally, with container/mount identity checked before and after. A disk hash alone
does not prove which config bytes a running process loaded: effective-config review
must establish that binding or remain unknown. Do not print environment, mounts,
config contents, unrestricted runtime inspection or private credentials. Docker
socket membership is privileged; prefer a reviewed narrow local helper rather than
granting the AI or collector runtime access. SSH, if selected, requires separately
authorized operator operation and a pinned host key; no arbitrary remote command.

Signed approval binds operator key identity, run ID, phase, unique challenge,
registration/catalogue/plan/review/code hashes, exact output roots, approval time,
expiry and earliest allowed operation. A receipt binds request identity, projection
hash, source reader identity and start/end times. Signature verifies the signer,
not the truth of configuration semantics. Independent source review remains a gate.
Owner selects trusted public keys and signature backend from installed tooling;
if none supports the agreed contract, report a dependency blocker without download.
Private signing material stays with the owner; public-key fixture tests use invented
keys/signatures. Cross-destination claim consistency must prevent duplicate capture.

## Deadlines, partitions and cleanup

Preserve current proposed budgets: 10 seconds per read, 120 seconds per pass,
at most 64 total reads, 1 MiB per projection and 8 MiB total. Bound raw response and
stderr bytes before projection as well; projection size does not bound raw input.
No automatic retry, background watch, infinite refresh or circuit recovery occurs.
Failure opens the acquisition circuit for this attempt and retains a failed claim.

Run acquisition in an owned process with a monotonic supervisor deadline and a
non-inheritable containment mechanism (Windows Job Object kill-on-close or reviewed
POSIX process group). A callback/thread timeout alone is insufficient. Proposed
deadline overshoot allowance is 1 second for termination/reaping; exceeding it
blocks promotion. Fake-clock tests check boundary arithmetic; local generated
blocked-child tests must measure real wall time and absence of surviving children
without network. Fake process success is not measured cancellation evidence.

Partition, changed UID/image/config, inaccessible destination, clock rollback,
unknown signer, byte overflow or timeout aborts metadata acquisition. No scoring,
injection, reload/restart or retry follows. Keep partial receipts and both output
claims; report mirror failure rather than silently certifying one copy. Cancellation
only terminates reader-owned processes, never lab services or stress helpers.
Cleanup Z remains an independent operator safety gate for A1 and has no proven
upper bound. This reader plan does not prove stress cessation or <60-second recovery.

## Alternatives and approval gates

Manual signed projections avoid installing a new live adapter but increase operator
work and do not demonstrate adapter cancellation. Central AI-side raw acquisition
would simplify code but violates the current data/credential boundary. The proposed
operator-owned projection path preserves the boundary at the cost of an explicit
deployment/authentication review and extra offline tests. Revisit if an existing
signed reader supplies the same closed contract with measured deadlines.

Implementation can be approved and tested entirely offline. Actual reader setup,
RBAC changes, helper installation and invocation each need their named scope; none
is authorized here. First permitted consideration of real operation is after
2026-10-12 12:00 +07, under separate permission and verified holdout/freeze policy.
Before A1, still required: effective source metadata/digest, catalogue metric names,
signed final amendments/H1–H5, valid attestation coverage, operator independent stop
procedure and explicit freeze release. Date alone opens none of these gates.

The existing attestation expiry is a document-derived expectation, not a current
scheduler finding. Operator verifies the real task after the permitted time and
reviews duration/end-only diff before any separate scheduler write. An extension
does not repair elapsed gaps. Proposed Oct 23 coverage remains unsigned/unapplied.

Security owner: project operator for real identities, privileges and deployment;
Codex for offline source/tests. Severity of a leaked raw secret or bypassed approval
would block promotion. Acceptance requires executed negative fixtures and measured
local cancellation evidence, then separately documented sanitized live proof.
