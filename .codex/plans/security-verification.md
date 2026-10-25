24 October Gate A COMPLETE for its approved scope:14 fresh actual-worker scratch
drills passed (seven each), with no application-service fault or monitored health
breach. Controller loss removed loads14.615s/14.584s; competing claims were denied,
explicit reconciliation passed and old episodes could not rearm. Full repository
gate2,206 passed, five skipped,75.89697% coverage;420 final Python pins match.
Recorded PID/start post-removal verification now covers both code paths and
holds the lock on mismatch. Helper and real resolver bytes are unchanged.
Scratch PID1/start/cgroup identity uses the existing explicit-request helper API,
hard-restricted in the harness; seven selector plus five binding checks pass.
One safe staging failure led to an offline harness repair and full worker1 restart;
failed attempts remain in the report. Real uninstall removed helper/active state
on both workers; independent readback checked all20 archived started episodes,
no owned scopes/processes, and retained archives. Same-hash reinstall and private
permissions/empty state readback passed. Scratch Pods removed; original lock idle;
app health passed. LAB2-STOP/RECOVER have scoped Gate A runtime proof, not blanket
production or physical-partition proof. Real Prometheus outage, interactive
console stop and node reboot were not induced. B/C/D remain unapproved.
Evidence: docs/evidence/lab-gate-a-complete-20261024/report.json and the human
results in docs/lab-gate-a-drill-results-20261024.md. Older checkpoints below
are historical and do not override this result.

24 October actual-worker checkpoint: scratch sentinel capture explicitly selects
namespace PID1 and checks start identity/cgroup membership; seven synthetic
selector cases pass. The installed helper and real-target resolver are unchanged.
Worker1 CPU expiry120.063s, memory expiry5.077s and owner stop0.051s passed.
Supervisor loss removed load0.069s after the owned supervisor kill, but its
post-check failed at fresh one-process resolution; classify incomplete, not pass.
All later cases stopped. Recorded PID/start preflight and sentinel readback pass;
the local operator post-check is repaired to reuse that explicit identity, with
no drill rerun. Scratch Pods removed by UID; both worker inventories clear,
original lock idle, app health passes. Helpers/audit directories remain.
Real uninstall/verify/reinstall is approved at Gate A's successful end but not
executed. LAB2-STOP has partial actual-worker evidence; LAB2-RECOVER and Gate A
remain incomplete. No Gate B/C/D or real-service fault approval is inferred.
Repository source is unchanged: existing2,198-test gate still matches420 hashes.
See docs/lab-gate-a-drill-results-20261024.md and its preserved receipts.

24 October final continuation: full regression2,198 passed, five skipped,
zero failures/errors,75.89697% coverage,420 source pins match. Exact-source
scrape-derived health admission passed. The approved helper was installed on both
workers and four scratch Pods became Ready. First identity staging failed before
any load; no later drill was attempted. Readback exposed a one-PID sentinel
assumption despite three processes including one namespace PID1; exact original
stderr was not retained. No identity file, episode state or fault scope exists
for that failed attempt. All four owned Pods were removed with UID preconditions;
both worker inventories clear, global lock idle, application health passed.
The helper/private directories and namespace/idle lock remain. LAB2-SLI now has
read-only positive admission evidence; actual-worker abort/expiry/recovery proof
is still pending. No Gate A pass or B/C/D approval is claimed. See
docs/evidence/lab-gate-a-preinstall-20261024.json and
docs/evidence/lab-gate-a-staging-stop-20261024.json.

24 October rate-window continuation: owner-authorized bounded aggregate checks
confirmed matching selectors, positive traffic and2/4/10 samples per series in
60/120/300s windows. The earlier absent outputs are present on retrospective
requery; their exact timing cause remains unproven. Window now derives as
ceil(4 x frontend scrape interval),120s for the observed30s metadata. Minimum
two samples per count/bucket series, complete finite outputs, positive traffic
and the unchanged two-interval source freshness remain required. Read-only
admission passed; actual Gate A rehearsal remains pending. LAB2-RECOVER measures
removal after a recognized trigger, not a guaranteed physical-onset response.
Full regression is running; no worker installation or fault yet.

24 October source-binding continuation: read-only target metadata established
frontend request metrics on otel-collector:8889 and readiness on
10.50.1.210:30081. The controller now binds those exact instances in target
metadata and metric selectors; duplicate matching, missing and unhealthy targets
remain rejected. Synthetic cases cover each denial and missing-rate admission.
The next live admission lacked frontend p95/traffic/error-rate outputs from the
unchanged60s query; LAB2-SLI remains blocked. No installation, scratch creation,
fault, bypass or live retry followed. The cause is unverified; this is not proof
of frontend illness. See docs/evidence/lab-gate-a-source-binding-20261024.json.
The full synthetic regression for this change passed:2,188 tests, five skipped,
zero failures/errors,75.89697% coverage; all420 Python source pins match.
Receipt: docs/evidence/lab-source-binding-verification-20261024.json.
The results below belong to the earlier maintenance checkpoint.

24 October maintenance final verification:2,182 passed, five skipped, zero
failures/errors, 75.89697% coverage; all420 final Python pins
match. Nine focused mocked cases and isolated Linux cancellation/archive checks
pass. docs/lab-gate-a-reconciliation-20261024.md contains exact unlock/uninstall
commands. Live Gate A remains STOPPED at source admission; no installation or
fault. No retry after first failed condition and no relaxation of source checks.

24 October Gate A owner conditions accepted; both VM211/212 Proxmox consoles
confirmed by the owner. Offline installer plan shown, no connection or mutation.
Added written reconciliation with a node cancellation barrier before CAS unlock;
uninstall archives root-owned audit records and removes the executable helper
only after both workers clear. Nine mocked cases and isolated Linux cancellation/
unsafe-state/archive/repeat checks pass. These are not actual-worker rehearsal.

FIRST LIVE ADMISSION FAILED before installation: ValueError("Ambiguous scrape
job") while reading active-target scrape metadata. No valid frontend health
result, helper install, scratch namespace, fault or retry. Stop live work and
preserve evidence docs/evidence/lab-gate-a-admission-failure-20261024.json. Do not
select/aggregate an instance automatically or weaken admission. Subsequent
continuation must establish exact job/instance binding read-only, then fix/test
offline. Gates B/C/D remain unapproved. Allow about2hours for later Gate A.

24 October safety-control final gate:2,173 passed, five skipped, zero failures/
errors, 75.89697% coverage. All418 Python source pins match.
Additional44 focused checks, six fabricated parser checks, isolated installer
creation/idempotence/denial checks and latest seven-case Linux cgroup rehearsal
pass. No worker installation or live fault. Gate A is now the required owner
checkpoint; docs/lab-gate-a-20261024.md gives exact scope and commands.

24 October real-worker qualification and offline safety-control update:
all four actual targets pass in-memory read-only preflight on both workers:
cgroup-v2, delegated empty Pod parents, exact limits, PID/start identity and
headroom. No helper file, app/config mutation or fault on those nodes. Evidence:
docs/evidence/lab-real-worker-preflight-20261024.json. SSH host-key verification
and BatchMode remain enabled; no credential file read or password prompt.

New operator controller gates heartbeats using finite/fresh frontend SLI,
readiness and exact target metadata. Shared scratch-namespace ConfigMap uses
resourceVersion CAS; no expiration/takeover and no release on uncertain cleanup.
Mocked tests cover conflicts, stale data, OOM/restarts, healthy completion,
automatic abort and unreconciled state. Installed root helper still needs actual
worker proof; Gate A requires explicit owner go. Scratch identities cannot name
application namespace; application identities cannot name rehearsal namespace.

Installer defaults offline; root installation requires explicit switch. Exact
source pin, restrictive root ownership/modes, no symlink and no overwrite on drift.
PowerShell parse/default checks plus isolated Linux installation/idempotence/
malformed-packet/existing-file denial self-check pass. No lab installation.
Scratch manifests passed client-side dry run only. Pause image digest confirmed
cached on both nodes. Seven scratch-only objects; no service-account token or
network ingress/egress. Future installed helper/audit footprint is disclosed.
See docs/lab-gate-a-20261024.md for scope, role, exclusions and live test IDs.

24 October completion of local training/export: three provisional Pod-resource
detectors saved, 120 fitting and 240 calibration rows, exact saved/reloaded
calibration parity. No held-out healthy or fault scoring. Final synthetic gate:
2,146 passed, five skipped, zero failures/errors, 75.89697% coverage; all416 source
pins match. Seven local Linux cgroup rehearsal cases pass including120-second
expiry. See docs/lab-local-implementation-20261023.md and its evidence links.
Actual node delegation, automated SLI/control wiring, cross-node serial ownership
and independent operator access remain live gates. No installation/injection.

# 23 October lab implementation update

This status supersedes earlier entries saying the helper is unbuilt. Exact
Pod-resource contract and immutable local model export are implemented. The
node-local helper uses an owned capped child under an already delegated Pod:
never moves app processes, enables target controllers or modifies Pod specs.
Container delegation was inspected read-only and rejected; Pod delegation on
both actual workers is not yet proven. CPU cap is 0.05 core; total memory cap is
10% of the declared Pod limit, with 4 MiB reserved inside it for helper overhead.
No automatic container/host fallback. Node preflight rejects absent delegation,
unbounded/different limits, changed app identity or unsafe memory headroom.

Local isolated Linux rehearsal covers independent owner stop, killed supervisor,
killed watcher, heartbeat expiry and full 120-second expiry with kernel caps,
repeat-safe cleanup and unrelated sentinel survival. This does not establish
node reboot/OS-hang recovery, lab access-path independence, cross-node serial
coordination or end-to-end SLI health wiring. No root helper installed in the
lab. No live fault, workload/config change, raw log/trace or secret read.

Only the explicitly selected 104-minute learning interval received an additional
narrow Pod-root numeric/clock query. The reserved healthy evaluation was neither
queried by the supplement nor used for fitting. Existing aggregate source
provenance remains owner-approved testbed data, not certified production health.
See docs/lab-local-implementation-20261023.md for final verification/artifact status.

# Kiểm tra demo hiện hành —15/10/2026

## Adaptive Analyze step 1 — 2026-10-20

Scope: source/feature-contract changes and isolated synthetic regressions only; no dataset adapters, benchmark training, live collection or injection. Owner: Codex. Existing API auth/HITL and frozen artifact trust boundaries remain in force.

| Case | Expected result | Verified result |
|---|---|---|
| ADAPT-01 selected-model missing/layout/schema/dimension failure | Stop; never fit or stage | API, GUI, CLI, helper and timeline regression cases passed |
| ADAPT-02 source/namespace identity, missing input and mask handling | No collision or manufactured healthy zero; UNKNOWN on missing support | Canonical projection, identity, reset/gap and mask tests passed |
| ADAPT-03 frozen transform compatibility | Bit-exact valid synthetic features and frozen-style scores; no real artifacts loaded | Independent pre-refactor replay passed in current and candidate-pinned numerical runtimes |

Full synthetic gate: 1,999 passed, 5 skipped, zero failures/errors, 75.04% coverage; `scratch/repo-synthetic-ezzsolwp/verification.json`, `full_gate_passed=true`. The separate pinned-runtime subset passed 21 tests but is not a full coverage gate. Details: `docs/adaptive-analyze-step1.md`. No infrastructure, hosting, data-store or production release change; rollback is a source revert/selecting the preserved frozen candidate. Runtime recovery timing was not measured.

### Owner-approved session-1 replay and inventory — 2026-10-21

Additional scope: only the named, previously approved numeric aggregate capture and trusted frozen candidate for offline parity; public-source inventory uses existing audit metadata and documentation. No raw logs, business records, public dataset payloads, protected partitions, endpoint collection, Advisor/provider calls, fitting, staging or faults. No application source changed; all 391 earlier full-gate Python hashes still match.

| Case | Expected result | Result / owner |
| --- | --- | --- |
| ADAPT-04 stored aggregate compatibility | Verify capture/model hashes and pins; match all saved entity/status counts and independent old arithmetic | PASS: 66,176 rows, 66,102 scoreable, 74 UNKNOWN; all counts and feature/mask/score equality pass. Receipt: `docs/evidence/adaptive-session1-parity-20261021.json`; code/evidence owner Codex; source/health truth remains owner responsibility |
| ADAPT-05 adaptive legacy-path exclusion | No compatible bundle returns UNSUPPORTED_PROFILE without reaching legacy 112-column construction or fitting | Required future routing integration test in saved plan; NOT implemented or marked passed in this inventory slice |
| INV-01 inventory provenance/completeness | Exactly the 12 catalogue sources; preserve holdout roles and distinguish historical training from certification | PASS: 12 unique table rows, GAIA/TrainTicketTrace remain reserved, 12 historical successes versus 0 eligible under old audit; no payload reads. Receipt: `docs/evidence/adaptive-analyze-inventory-20261021.json` |

Replay audit guard denied bytecode-cache reads and one socket bind; source imports and numerical verification completed. No successful network access was authorized. This is Python process auditing, not an OS sandbox or production security proof. Inventory/adapters are separate acceptance stages; stop for the user's source-selection review. Rollback affects only the added documentation/receipts and scratch harness; original source inputs/artifacts remain intact.

### Numeric-only public adapters and split contracts — 2026-10-21

Owner approved RCAEval/Eadro/Open5GS adapters, with the existing lab candidate as reference, after committing step 1/parity as `da211bb`. Scope: new offline Python readers/transformations and metadata-only split planning, tested with generated numeric files. Only Eadro directory entries/file sizes were inspected (302 files; zero payload/archive-member reads). No new runtime dependency, transport, real-data store, API endpoint, model loader, fitting/calibration execution or integration into staging/execution was added.

| Case | Expected result | Actual / owner |
| --- | --- | --- |
| PMA-01 input scope/budgets | Explicit file/hash; bounded bytes, points, series, cells and total series × window-bin allocation; no raw log/trace route or directory discovery | Synthetic hash, malformed CSV/JSON, schema, byte/row/cell/window/product budget and wrong-source cases pass; product guards run before bin/column expansion; Codex |
| PMA-02 semantics/quality | Explicit units, clocks, identity and gauge/counter/quantile meaning; no zero-fill, reset repair or percentile pooling; preserve observed saturation above 1 | Synthetic zeros/spikes/over-capacity saturation/missingness, conversion overflow, counters/resets/gaps, quantile and duplicate conflicts pass; Codex |
| PMA-03 entity isolation | Preserve source/application/run/namespace and every Open5GS source label; require exact reviewed identity joins | Three source formats retain separate scoped keys; label dropping, incomplete joins and namespace/kind mismatches reject; Codex |
| PMA-04 leakage boundaries | Whole-application holdouts Open5GS/SocialNetwork; acquisition hashes/roles isolated; only earlier verified healthy portions, with dependency purges | Synthetic role/duplicate tests pass; short or unverified/later support is UNAVAILABLE; actual data readiness remains unverified |
| PMA-05 metadata inventory | List filenames/sizes without opening archive/telemetry/labels; no filename-derived health certificate | Metadata command and read-denial fixture pass; actual seven TT hours/chronology not established; data/healthy truth owner |
| PMA-06 no promotion | Adapter output and PLANNED split metadata never assert benchmark accuracy, profile certification or execution authority | No fitter/router/runner invocation exists in these additions; required-input projection returns SCOREABLE/UNKNOWN only; Codex |

Focused adapter/split assertions: 58 passed in the candidate-pinned runtime, zero failures/errors; their diagnostic run retains the unchanged whole-package coverage threshold and is not a full-gate pass. Final full gate: 2,057 passed, 5 skipped, zero failures/errors, 75.3268% coverage, full_gate_passed=true (`scratch/repo-synthetic-k0zvzqot/verification.json`). All 396 Python pins match; all 391 checkpoint Python files remain unchanged. Details and compact receipt: `docs/adaptive-analyze-step2b-20261021.md`. Actual public-data mappings, episode labels, healthy coverage and transfer results remain outside this synthetic evidence. Scope severity is high for mistaken input semantics/leakage or accidental eligibility promotion; code remediation owner Codex, dataset provenance/healthy acceptance owner user.

The import-only diagnostic reproduced the socket bind in urllib3's import-time IPv6 loopback probe; the attempt remained denied. No transport permission or library guard was changed. Performance profiling/vectorization is deferred. Rollback removes/reverts only these isolated additions and documentation changes; preserve the `da211bb` checkpoint and every existing dataset/capture/model artifact. No lab or state-store recovery action is needed.

User đã chốt [plan gọn](../../docs/demo-working-plan.md): demo hoạt động đúng,
không quy trình chứng thực. Không yêu cầu Ed25519, private-key custody, public-key
anchor, signed amendments/H1–H5/projections hoặc named freeze release cho demo.

Giữ các kiểm tra thực tế: isolated synthetic tests và dữ liệu aggregate được
phân loại phù hợp; không secrets/holdout/raw records; model/input/threshold đúng;
missing/UID lạ UNKNOWN; API auth/HITL; đúng target, resource cap, fault<=600s,
stop/recovery độc lập. Không thay production certification/fixture isolation.
D1/D2 demo dùng effective config + quan sát ngắn, không đo từng role theo protocol
chứng thực cũ. Dưới đây là lịch sử implementation/tests, không là danh sách việc
chữ ký/custody owner còn phải hoàn thành. Sửa docs không cần một full gate mới.

---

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

The earlier full 5b design remains unchanged in `docs/lab-domain-observer-5b-plan.md`.
The owner subsequently approved offline OPERATOR-RUN source work only. Current
handoff is `docs/lab-domain-observer-5b-operator-handoff.md`; its metadata-only
admission retains source-authentication, loaded-config, certification, capture
and scoring authority as false. No real reader, lab, scheduler or injection was run.

## Operator-run 5b security verification

Actor: project owner supplies projections/hashes; Codex writes source and tests on
fabricated data only. Source/network trust is weaker than signed acquisition;
JSON approval references are not authenticated actors. State stores are generated
test directories and prospective immutable metadata mirrors, not business data.

| Case | Expected / exercised evidence | Severity / remediation owner |
| --- | --- | --- |
| OR-01 exact source/path/GET/context/selector | Policy negative cases; no POST/config/list/watch/shell route | High / Codex source |
| OR-02 credential plugins/proxy/insecure TLS | Invented JSON kubeconfig accepts embedded token/cert only; wrong context/plugin/key path denied | High / Codex source; real owner runtime pending |
| OR-03 raw secret/config/annotation retention | Synthetic canaries absent from projection and partial failure audit; VM returns hashes only | High / Codex source |
| OR-04 hang/flood/descendant/unread stdin | Fixed fabricated child; Windows active job count zero, worker reap, output caps, measured overshoot <1s | High / Codex source; POSIX and real tools unmeasured |
| OR-05 code/binary binding | Complete package map + fixed scripts verified before worker package import; named binary byte pin; drift refused | High / Codex source; external interpreter/libs owner-controlled |
| OR-06 publication/hash/schema/phase/UID/config | Separate metadata admission rejects stale publication, malformed/extra fields, identity drift, copied receipt | High / Codex importer |
| OR-07 pair budget / source promotion | Combined 64 reads / 8MiB raw, bounded source spans; ancestor cannot assert certification/capture/score | High / Codex importer |
| OR-08 immutable roots/claim/concurrency | Two roots locked in fixed order; partial/fail/consumed phases cannot retry; NTFS stream filename refused | High / Codex importer; physical backup independence owner-controlled |
| OR-09 synthetic boundary | Actual reader/HTTP/process acquisition denied; only fixed audited fixture children admitted | High / Codex harness; Python audit is not OS sandbox |
| OR-10 A1 readiness / browser / scheduler | No automatic promotion; signed gates, browser acceptance, actual task diff and freeze release pending | High / project owner |

Target diagnostics retain unchanged repository coverage configuration and mark
full gate false. The current clean-code full receipt and 5b report/index determine
final pass counts and coverage; do not substitute the earlier 228-test subset or
successful callback fixtures for that gate. Existing shared atomic_io code and
strict certification/scoring admission are not weakened by this route.

## VM stdlib / metadata bridge v2 (owner-approved offline part a, 2026-10-14)

Scope: fixed .220 spec, source/metadata projection only; all executed data is
newly fabricated. Codex has no VM/SSH/Docker/scheduler/capture/scoring authority.
Operator supplies future hashes/projections and retains credentials/host trust.
The VM script imports stdlib only; workstation importer dependencies are unchanged.

| Case | Expected and fixture evidence | Severity / owner |
| --- | --- | --- |
| VM2-01 package boundary | AST verifies script/bootstrap/loader stdlib imports; no project/site import or VM self-file dependency | High / Codex source; VM prereqs owner |
| VM2-02 frame/schema/input | Exact source and payload pins, EOF, caps, duplicated/nonfinite JSON, partial/trailing/hash mismatch reject before exec | High / Codex fixture; owner binary transport |
| VM2-03 fixed source read | Named inspect, Unix socket, no Env/exec/shell mutation, read-only mount, before/after config/binary/container identity; canary not retained | High / Codex source; actual owner runtime unknown |
| VM2-04 remote lifecycle | Bootstrap timer before frame; worker remaining timer before GO, own session/group, WNOWAIT, bounded stdout/stderr/backpressure and cleanup failure reject | High / Codex control-flow fixtures; Linux measurements pending |
| VM2-05 bridge provenance | Actual script/bootstrap/loader pins separated from workstation code map and unsigned A1 design reference; no source authentication/promotion | High / Codex importer |
| VM2-06 admission/ancestry | Closed v1/v2 branches; rehashed forgery/extra fields/promotion/timing rejected; reader version/pins fixed across pair | High / Codex fixtures |
| VM2-07 immutable file evidence | Mirrored claim/failure, no overwrite/retry of consumed phase; independent backup remains owner obligation | High / Codex importer; physical backup owner |
| VM2-08 fixture/global state regression | Full run found PySide import hook interaction with os.name mock; fixed using closed module injection, not weaker harness | Medium / Codex tests; failed run retained |

Tests are fixture and Windows full-repository evidence, not Linux containment or
live source proof. The verification report records original failures and retest.
No production gate, network allowance, coverage threshold or strict capture/scoring
guard is weakened. Syscalls blocked in uninterruptible kernel I/O, processes escaping
the owned session/group, SSH/OS/Docker writes and adversarial file replacement between
observations remain limits; do not derive cleanup Z or source CLEAN from these tests.

## Frozen DEMO scorer c (2026-10-14, offline only)

Scope: generated fixture files/estimators in the isolated runner; no real candidate,
historical model/score data, network, lab, scheduler, deployment or injection.
Consumer state stores are immutable generated mirrors; operator/source trust and
physical D: independence remain unverified. Hashes do not authenticate pickle code.

| Case | Exercised expectation | Severity / owner |
| --- | --- | --- |
| FZ-01 real candidate/root/lifetime | Real manifest and non-run roots denied before reads; fixture cannot outlive guard | High / Codex source; real runtime gate pending |
| FZ-02 executable artifact integrity | Every model snapshot verified before deserialize; exact BytesIO used; tamper/version/path/JSON/byte-limit denial | High / Codex source; owner-trusted bytes only |
| FZ-03 projection/quality isolation | Scaler dimension/columns/positive denominator checked before load; unqualified/duplicate rows denied; unknown UID/missing input retained UNKNOWN | High / Codex source; actual quality contract blocked |
| FZ-04 frozen one-shot score | Strict tie negative; full per-group curve/abstentions retained; quality+mirrored claim before load; invalid/empty no load; failure burns claim/no rescore | High / Codex consumer; no signature/auth claim |
| FZ-05 A2 policy retention | Candidate manifest pinned across retry along with model/source/threshold and nonoverlap; v1 callback path separate | High / Codex consumer; actual retry amendment unsigned |
| FZ-06 fixed child bootstrap | Full run exposed cold-import deadline failures; direct same Python audit hook removes unused storage/history startup, with parent native-lock guard unchanged | Medium / Codex fixture; budgets/reap/caps unchanged |

Passing clean-code receipt at `190acb8`: 1,681 passed,5 skipped,0 failures/errors,
74.1049787420034% coverage, full_gate_passed=true. Earlier 3-failure full run and
42/61-test diagnostic receipts are retained separately. Details, hashes and limits
are in `docs/lab-domain-frozen-demo-c-verification-20261014.md` and its JSON report.
No result opens (b), real load/scoring, A1, signatures, Linux qualification or freeze.

## Identity/event and D7 pure fixture admission (2026-10-15)

Design: `docs/lab-domain-demo-admission-contract-20261015-draft.md`. Owner approved
pure validators/synthetic tests and a fake verifier interface only. New module
and tests use fabricated in-memory documents; no new dependency or live adapter.
Operator authentication, actual event projections, runtime/source proof, private
key custody, real model load and(b)/A1 remain separately gated. Full verification
is `docs/lab-domain-admission-validator-verification-20261015.md` and its JSON.

| Cases | Expected result | Actual result / retest evidence | Severity / owner |
| --- | --- | --- | --- |
| ID-01..02, EV-01..02 | Exact fixture source/entity/actor/target; unexpected/incomplete event refs denied; no CLEAN | Fixture binding/state/negative cases pass; actual receipt content/source/operator truth unverified | High / Codex pure checks; owner actual evidence |
| D7-01..04 | Per-interval gap<=240s, boundaries/chain/source/audit intact; full audit accounting cannot hide invalid interval; strict baseline unchanged | Positive/negative fixture cases plus existing baseline regressions pass; no live health/source certification | High / Codex; real health/cleanup proof separate |
| B-01..02, RET-01 | Missing contract hash refs, wrong provenance, real candidate or ambiguous retry denied; result never grants execution rights | Fixture negatives pass; no adapter/claim/dispatch/load path added | High / Codex; real signature/contracts still pending |
| MAP-01 | Pinned version/hash/projector, exact phase/event refs and accounting; no timestamp-only joins or duplicate actions | Fixture negative cases pass; actual projector/receipt authentication not implemented | High / Codex future projector; owner real projection |
| AUTH-01 | Fake verifier exercises exact key/domain/payload/signature acceptance and denials; true cryptography needs reviewed provider | MOCK control-flow cases pass, including verifier exception/truthy non-bool; Ed25519 unimplemented/unverified | High / Codex future verifier; owner key custody/anchor |
| D7-05..06 | Per-attempt continuity, fresh referenced BEFORE and bound audit head/end; integer240000000us allowed,240001000us denied | Outside-gap, straddling-gap, malformed BEFORE delta and handoff-head mismatch fixtures pass | High / Codex; owner final amendment |

Final corrected code `02f88b3`:1783 passed,5 skipped,0 failed/errors,
74.29324106475839% entire chaosgen, unchanged70% threshold, full_gate_passed=true.
102 new module cases;373 current source pins match,371 prior pins unchanged.
Earlier full e4a3e31 passed1780 tests, retained separately before the audit-head
correction. All subset exits1 were the unchanged coverage gate, not assertions.
Mock signature, fixture receipt references and Python audit guards do not prove
Ed25519, real actor identity, source completeness, health/stop truth or OS isolation.

## Offline D1/D2 measurement preparation and review (2026-10-15)

Owner authorized autonomous project implementation. Code `b4d9a45` adds no
dependency, network dispatch, model deserialization or admission integration.
Inputs exercised are generated synthetic data; future operator inputs must be
sanitized aggregate projections, never raw records, secrets or sensitive logs.
Source/TSDB/identity truth remains owner responsibility; hashes bind bytes only.

| Cases | Expected | Actual / remediation owner |
| --- | --- | --- |
| MEAS-01 inventory/type/identity | Closed per-role independent assertions, exact selectors, finite/+Inf buckets; no surviving-response inventory | Synthetic positive/negative cases pass; real ownership/instrumentation witness owner |
| MEAS-02 budgets/input | Bound request/row/byte/time caps; pinned same bytes; duplicate/nonfinite JSON denied without echo | Synthetic cases pass; CLI works with isolated stdlib startup; measured endpoint capacity owner |
| MEAS-03 clocks | Record age/gap per series, missing/reset/epoch/future/nonincreasing/drift/partial failures block | Synthetic cases pass; real original-clock provenance and per-role bounds owner; Codex integration after contract |
| MEAS-04 no promotion | Healthy-looking input only REVIEW_REQUIRED; CLEAN/auth/bounds/accepted D1/D2/execution stay false | Synthetic cases pass; no actual source proof inferred |
| MEAS-05 local file scope | Explicit JSON/hash pair, protected paths denied, no discovery/overwrite/transport | Generated-file CLI cases pass; denylist is defense in depth, not real-data classification or OS isolation |

Severity: high for accidental evidence promotion/data or source confusion; owner
of code remediation Codex, operational source/custody/backup/acceptance owner.
Full gate results/receipt are recorded in the measurement verification report.
Node Advisor harness is separate synthetic UI evidence, not browser acceptance.
Final full gate:1876 passed,5 skipped,0 failed/errors;74.51018579830951% whole
chaosgen,97.5% new module, full_gate_passed=true.376 current source pins match;
373 prior pins unchanged. Receipt: scratch/repo-synthetic-3ejbhl3v/verification.json,
SHA2568f205beb9afbffc0ddfed8799c5a5f28258c05422dfd51be71024d63626d1e3d.

## Deterministic saved-response projector (2026-10-15, code88333f2)

Synthetic saved numeric bodies only; no new dependency, source acquisition,
credential access, admission integration or model loading. Actual saved inputs
must be operator-approved sanitized aggregates; base64 is not sanitization.

| Cases | Expected | Result / owner |
| --- | --- | --- |
| PROJ-01 pins/accounting | Canonical manifest/request-plan binding; compute body hash/bytes/rows instead of supplied counters | Synthetic positive/negative cases pass; source provenance owner |
| PROJ-02 exact matrix | Exact labels/one series/grid, no duplicate slots/keys/nonfinite samples or timestamp rounding | Synthetic cases pass including decimal exponent overflow; code remediation Codex |
| PROJ-03 failure propagation | Missing/error/warning/empty/drift cannot produce complete/accepted evidence; errors not echoed | Synthetic cases pass; actual acquisition receipt ancestry owner |
| PROJ-04 no authority | REVIEW_REQUIRED at best, accepted D1/D2/auth/execution false | Synthetic cases pass; real bounds/source/runtime blocked |
| UI-REAL-01 | Actual browser viewport/keyboard/export/network/storage proof | BLOCKED by official file-URL policy; limited alternate-tool render is not acceptance; owner direct browser |
| BACKUP-01 | Wrong pin rejected before writes; scoped hash-copy-restore with no overwrite | Script syntax/negative check passed; actual package receipt generated after snapshot in scratch |

Full gate1927 passed,5 skipped,0 failed/errors;74.61234299891456% whole chaosgen,
96.96969696969697% measurement module;full_gate_passed=true;377 current Python pins,
373 old pins unchanged. Receipt scratch/repo-synthetic-7tdh7tbo/verification.json,
SHA2560d5c4b35ca009221045f1a5c1cfd5c0f728f75ddd9be78b1dc1831421cd3cd96.
51 new projector cases; prior focused143 excluded the last decimal-overflow case.
High severity for false source/acceptance promotion; owner/source custody and
off-host backup remain human-owned evidence, not implied by fixture success.

## Adaptive comparison runner — 2026-10-21

Scope: offline Python runner, split planner, CLI and isolated fabricated numeric
fixtures. Owner: Codex. Step 2B committed 8d60031; revised design 13fc7a4 recorded
before fitting/scoring. No public payload reads, lab access, model promotion,
network transport, UI/API integration or external state stores in this slice.
Human reviewers retain source provenance, independence and label certification.

| Case | Expected | Actual / owner |
| --- | --- | --- |
| AB-01 split/identity | All TT copies excluded from shared training; aliases/hash collisions, namespace/run mismatch and overlapping/purge violations fail before fit | PASS: role/hash/identity/purge negatives before fitting; acquisition independence still human-reviewed / Codex |
| AB-02 preprocessing | B retains A's exact preprocessing/model; test faults cannot change fitted values or cutoffs | PASS: exact A/B model and preprocessing identity; changed fault values leave all fitting/cutoffs unchanged / Codex |
| AB-03 support | Healthy dependencies explicitly covered; missing bins UNKNOWN; insufficient history unavailable, no fallback | PASS: warm-up support denial, missing-bin UNKNOWN and no local fallback / Codex |
| AB-04 chronology | Later support denied by default; explicit retrospective mode labeled; SocialNetwork uses separate acquisitions | PASS: explicit retrospective only, separate SocialNetwork runs, later same-acquisition support denied / Codex |
| AB-05 clocks/labels | Bin-end confirmation; gaps/UNKNOWN break streaks; conservative ties; incomplete follow-up unavailable; unlabeled recovery excluded | PASS: two-bin availability clock, gaps/abstentions, ties and incomplete follow-up fixtures / Codex |
| AB-06 bounds/files | Hash-pinned explicit numeric files, provenance assertion, scoped paths, no archive/log discovery; byte/row/cell caps; explicit CLI execution; no overwrite | PASS: CLI adapter/hash/path/provenance/no-overwrite/execution fixtures; adapter bounds tested, global caps source-reviewed / Codex |
| AB-07 uncertainty | One acquisition cannot claim independent-run intervals; actual calibration resolution and denominators reported | PASS: one-run intervals unavailable, conservative short-sample calibration and exposure denominators / Codex |

Severity: high for leakage or false evidence claims; remediation owner Codex.
Python audit isolation is test evidence, not an OS sandbox or data certification.
No new hosting service or dependency; hosting/cost gates are inapplicable here.
Rollback is to stop using the offline runner; no stateful or runtime rollback.

Final evidence: 2084 passed, 5 skipped, zero failures/errors, 75.60560671622471% coverage.
85 candidate-pinned focused assertions passed; subset coverage exit1 is not a full-gate pass.
Receipts: scratch/repo-synthetic-ffnf4ae9/verification.json and
scratch/repo-synthetic-_clxivlm/verification.json. All 399 current source pins match.
No public-source payloads or real models were loaded. Runner remains uncommitted for review.

## TrainTicket numeric declaration review — 2026-10-21

User-authorized scope: bounded TrainTicket headers, time samples, few numeric
rows and experiment-label metadata from Eadro/RCAEval. Runner committed d66a139.
No other application, held-out source, raw log/trace member or secret inspected.
Two Eadro fault-acquisition CSVs and six selected healthy-archive metric members
were previewed, plus five RCAEval numeric JSON prefixes/tails and their tiny
injection timestamp files. Three Eadro label metadata files were read. Archives
were not extracted; mixed archives and complete metric files were not hashed.
Source files were not modified. Python audit scope guard is not OS isolation.

| Case / finding | Evidence and actual outcome | Owner / next action |
| --- | --- | --- |
| TT-DATA-01 scope/provenance | Explicit file allowlist, stdlib-only preview, three head/tail rows reported per input; no model imports or public scoring. Curated preview and draft JSON saved | Codex scoped inspection; human final provenance/semantic acceptance |
| TT-UNIT-01 units and temporality | Fractional memory values and falling RX/TX samples do not establish physical units or counter semantics. CPU scale/denominator remains unverified | High: resolve original export/query formulas before profile admission |
| TT-CLOCK-01 exact onset | Real fractional/non-minute onsets conflict with current aligned episode contract. No rounding or execution attempted | High: Codex propose/test separate exact-onset field after review |
| TT-CLOCK-02 episode contamination | Next fault/acquisition end truncates all nine 15-minute windows in sampled Eadro acquisition; short recovery can remain in rolling dependencies | High: censor competing faults, retain exact onset, do not label recovery healthy |
| TT-SCOPE-01 deployment boundaries | Same application does not establish same deployment. Eadro 2022 and RCAEval sampled 2023/2024 domains kept separate in draft | High: separate benchmark invocations/history; never pool adaptation by application alone |
| TT-SUPPORT-01 history | RCAEval previews show 8/12-minute pre-fault endpoint spans; no full continuity/common-series proof. Named Eadro healthy label files have empty fault lists, but full valid-row coverage is pending | Codex complete only reviewed numeric validation later; human review gate remains |

Report: docs/trainticket-declaration-review-20261021.md. Machine draft schema
trainticket-declaration-draft/1 is deliberately non-executable and not the runner
input schema. Unknown full hashes and units are explicit, never guessed. Existing
399 Python source pins remain unchanged; no new application test run is claimed
for this documents-only slice. Next public-data execution remains stopped for
review. Rollback discards draft documents; no runtime/store or source-data rollback.

## Eadro local-only execution slice — 2026-10-21

User authorized local C versus median/IQR baseline on verified Eadro TrainTicket
numeric metrics, including named metric members in two healthy archives. Protocol
48a3129 predates new fault-value inspection/scoring. No RCAEval fitting or shared
A/B execution, no raw log/trace members, secrets, lab access or source mutations.
All nine fault label files passed metadata validation, with 81 labeled injections.
Source selection uses metadata, not outcomes. Numerical/source consistency is
checked before fitting; unknown units are retained as opaque exported channels.

| Case | Expected / actual evidence | Owner |
| --- | --- | --- |
| EL-01 lane/scope | Distinct 28 native values +28 masks; no physical aliases; A/B explicit unavailable; source/cross-domain operations rejected before fit. Final 56 focused checks passed; prior full model/timing gate: 2,100 passed, five skipped, 75.6866% coverage | Codex |
| EL-02 exact time | Exact fractional onset separate from aligned bin grid; two fully post-onset bins; delay subtracts exact onset; next fault/end censors follow-up; raw dependency purge preserved | Codex; exact fractional onset/delay/censoring checks pass |
| EL-03 numeric data | Fixed seven-column schema, bounded CSV/archive readers, full selected metric-byte pins, no counter conversion, no source-data writes. Only numeric archive members opened | Codex; bounded preparation/archive-reader fixtures pass |
| EL-04 leakage/evidence | Fit/calibration only named first healthy acquisition; second untouched healthy acquisition; fault folders cannot change fitting parameters; all exclusions retained | Codex; fixed-recipe test suite passes; first full numeric preparation validated all 11 acquisitions, no malformed cells or missing stored seconds |
| EL-05 runtime boundary | Separate scoped numeric-read allowance, isolated environment/output, Python network/process/file guard; repository synthetic boundary unchanged. No OS sandbox claim | Codex; actual numeric replay completed; exact file-byte hashes and all row-score/event/threshold parity verified |

Severity high for lane bypass, clock bias, leakage or false authority. No hosting
or runtime rollout is involved. Rollback leaves the offline driver unused and
retains evidence. Local-only numerical results will not certify units, capacity,
transfer, causal attribution or independent resets between recordings.

Verification detail, 2026-10-22: full receipt `scratch/repo-synthetic-rnvhxkw4/verification.json` passed before a serialization-only correction. Windows text newline translation caused first-run logical JSON hashes to differ from saved file-byte hashes. Binary exclusive writes now pin the exact saved bytes; the no-overwrite/disk-hash regression passes. Final candidate-pinned focused receipt `scratch/repo-synthetic-x06i0ljj/verification.json`: 56 passed, zero failures/errors/skips; its subset coverage exit1 is expected, not a full-gate pass. At the original local checkpoint, all 402 Python pins matched that focused receipt. The full receipt matches 400; only the offline writer and its test changed afterward. A duplicate full run at `scratch/repo-synthetic-zbs2955r` was deliberately stopped; no second full pass is claimed.

Final authorized local execution, 2026-10-22: `scratch/eadro-local-sj9kh3ri/receipt.json`, 11 acquisitions, 81 episodes, 2,007,801 numeric rows, no candidate-input exclusions, no log/trace payloads. Both exact saved-file hashes verify; source pins match the final focused receipt. All parsed scoring results match the diagnostic first run; input manifests match as parsed objects, while serialized key ordering changes the manifest-byte hash metadata. IF: 69/81 five-minute indications, 20 false service-alert events; baseline: 47/81, 15 events; healthy exposure 57.15 service-hours. A/B remain blocked, all 81 longer windows censored, and one healthy evaluation recording cannot support between-recording false-alert uncertainty. Guard denied socket construction/hostname access; no network exception was granted. No OS sandbox or causal/live proof claimed. Full report and curated evidence: `docs/eadro-local-results-20261022.md`, `docs/evidence/eadro-local-verification-20261022.json`. No runtime promotion, source-data write, lab access or injection. Review boundary reached.

## Eadro diagnostic follow-up — 2026-10-22

Scope is the same approved aggregate numeric testbed data and labels. No new
application, raw log/trace payload, dependency installation or operational target.
Fixed protocol bytes were recorded before the new measurements; the original
fault outcomes were already known, so this remains a reused-data diagnostic.

| Case | Expected result / actual evidence | Owner |
| --- | --- | --- |
| EF-01 service identity | Exact label alias to one source/run-scoped service; wrong-service alert must not count; collisions fail | Codex: synthetic cases pass; actual 2% matched indications IF 56/81, baseline 25/81 |
| EF-02 coincidence | Same 5,000 seeded pseudo-onsets/service assignments, full follow-up and all-service scoreability; gaps unavailable | Codex: vectorized rule matches existing exact-time kernel; all 5,000 actual windows eligible |
| EF-03 cutoff leakage | Four predeclared targets; calibration only; fault-score changes cannot alter cutoffs | Codex: synthetic end-to-end test passes; 2% old metrics and all original row scores/events/thresholds replay exactly |
| EF-04 incidents | Same-minute confirmations merged; adjacent minutes kept separate | Codex: grouping test passes; 2% IF 20 events to 19 incidents, baseline 15 to 15 |
| EF-05 boundary | Protocol pin before preparation; exact read-only metrics/archive allowlist unchanged; scratch-only writes/network denial | Codex: first attempt stopped on source-document guard; bounded protocol read moved to initialization, no read permission widened; actual run completed with socket operations denied |
| EF-06 acceptance | Full repository suite on frozen final sources before commit; focused pinned tests separate from full coverage | Codex: full gate passed, 2,114 passed/five skipped/zero failures or errors, 75.75137111517367% coverage; 69 pinned focused checks passed; all 405 source pins match both receipts |

Severity high for leakage, wrong scope or falsely causal/independent evidence;
medium for grouping/denominator errors. Retain first failed run and superseded
partial checks. Actual run `scratch/eadro-local-fmwakj66`; exact output/source
hashes verified. NumPy RNG seed42; no independent-window uncertainty claim.
Semantics review leaves the unknown-unit shared-admission gate unchanged.
Cost/hosting gates are inapplicable: no service or infrastructure is added.
Rollback leaves the offline driver unused and retains evidence; no state store,
source data, existing candidate or runtime deployment changed.

Final follow-up acceptance: full receipt `scratch/repo-synthetic-6j14r8op/verification.json`, focused receipt `scratch/repo-synthetic-2vltxlr8/verification.json`. Both pin all 405 current Python files and all pins verify. The full suite includes the Windows saved-byte hashing regression. Focused exit1 reflects subset coverage only; it is not a failed assertion or a second full-gate claim. Source/result/input/protocol/plot hashes and original scoring parity verified in `docs/evidence/eadro-local-followup-verification-20261022.json`; final report `docs/eadro-local-followup-results-20261022.md`. No new model/source change occurred during this accepted final full run. Final XML/SVG trailing whitespace normalized without altering plotted data. Authorized local commit may now proceed; no publishing or live operation.

## Per-service statistical extra — 2026-10-22

Authorized scope: same aggregate Eadro numeric acquisitions/labels; one explicit
per-service median/IQR baseline. Source data, network permission, held-out sources,
selected-model inference, runtime defaults and frozen candidate remain unchanged.
New protocol pin predates implementation/scoring; final recordings are reused.

| Case | Expected / actual result | Owner |
| --- | --- | --- |
| PS-01 identity/support | Exact local service/domain binding; all support validated before fitting; no fallback for unknown/short support | Codex: synthetic scope/service/short/NaN tests pass; 27 actual services, 30 fit/60 calibration rows each |
| PS-02 scales/quality | Train-only center/IQR/floor, valid zero preserved, finite flat-feature scales; missing values UNKNOWN | Codex: zero/flat/missing fixtures pass; 176/756 actual scales have zero IQR with retained floor |
| PS-03 leakage | Fault values cannot affect fitting/cutoffs; calibration values cannot affect fitting; prior points unmodified | Codex: mutation fixtures pass; all eight committed reference points, original scores/events/thresholds and exact pseudo-onset plan match |
| PS-04 alert evidence | Report row/time load and healthy-window indications beside grouped incident-start rates | Codex: actual 2% per-service rule 54/81 matched indications but 16.01% healthy row exceedance and 100% any-service healthy-window indication; no selected cutoff |
| PS-05 data/feasibility | Existing bounded readers and source protocol pins; feasibility uses saved inventory/evidence, not new dataset reads | Codex: exact output/input/source hashes verify; no logs/traces/new sources/live data; socket operations denied, no OS sandbox claim |
| PS-06 acceptance | Full repository gate before commit; final focused pin verification | Codex: 2,121 full-suite tests passed, five skipped, zero failures/errors, 75.81749326341854% coverage; 76 focused assertions passed, subset coverage exit1 expected; all 407 pins match both final receipts |

High severity for leakage, wrong-scope fitting or fallback; medium for misleading
incident denominators and falsely generalised claims. Actual output retained in
`scratch/eadro-local-_5o_tcnq`; reports/evidence under docs. No dependency installs
or hosting/cost change. Restore only reviewed offline source changes if needed;
leave this extra unused and retain results. No input/store/runtime rollback.

Final per-service acceptance: `scratch/repo-synthetic-z9yk4lxj/verification.json` full gate passed; `scratch/repo-synthetic-v_gdvyqp/verification.json` 76 focused assertions passed. All 407 source hashes and exact saved protocol/result/input/plot hashes verify. Original eight reference points, exact random sample plan and original scoring outputs remain unchanged. Measurements and verification copied under `docs/evidence/eadro-per-service-*`; report `docs/eadro-per-service-results-20261022.md`. At the existing 2% budget the new rule detects 54/81 injected-service windows versus IF 56/81, but has 16.01% healthy row exceedance and 100% any-service healthy-window indication. Incident-start count alone is not alarm occupancy. No retuned setting, new shared representation or runtime promotion. Self-baseline feasibility uses saved metadata/approved evidence only. Authorized local commit follows this completed gate.

## TrainTicket freeze / SocialNetwork label readiness — 2026-10-22

User freezes TrainTicket results, forbids further tuning/replays, and keeps the
shared self-baseline experiment as future work unless explicitly requested.
Only check whether SocialNetwork can support the unchanged fresh evaluation.

| Case | Expected / actual evidence | Owner |
| --- | --- | --- |
| FR-01 freeze | No TrainTicket metric access, fit, scoring or replay; source/result artifacts retained | Codex: no replay; all 407 Python pins match prior accepted full gate and frozen artifacts hashed |
| SN-R01 scope | Only seven bounded named experiment-label JSON files; no metrics, archive members, logs/traces or new source | Codex: three empty-fault healthy labels and four valid nine-episode schedules read; hashes and exact clocks saved |
| SN-R02 eligibility | Stop if complete primary follow-up unavailable, without changing the recipe or counting censored episodes as misses | Codex: 0/36 eligible for 300 seconds; exact follow-up 151.47773385047913–162.96509790420532 seconds; no model imported/fitted/scored |
| SN-R03 history | Distinguish same 30/60-minute recipe from earlier conditional 15/15-minute SN plan | Codex: each healthy label allows at most 16 post-warm-up minute bins; coverage unverified; both alternatives still blocked for five-minute recall |
| SN-R04 verification | Source/document guard configuration is not an OS boundary or an executed denial test | Codex: exact-read allowlist and network/process/discovery denial source-reviewed; no denial probes claimed; JSON evidence reconciled and all prior Python pins unchanged |

Severity high for unauthorised replay, invented healthy coverage or false recall;
owner Codex. The metadata gate fails closed before any metric processing.
Evidence: `docs/eadro-freeze-and-socialnetwork-readiness-20261022.md` and
`docs/evidence/eadro-freeze-readiness-verification-20261022.json`. No fresh test
suite claimed for this source-unchanged documentation/metadata task. No runtime,
hosting/cost, dependency or data-store changes; rollback affects docs only and
retains frozen scientific artifacts. A changed horizon/feature/confirmation
recipe would be a separate later experiment, not an automatic fallback.
# Proposed second-application lab experiment, 2026-10-22

Current23October revision supersedes24/60 attempts:16 CPU/memory attempts, no
network privilege/rule mutation or netns cleanup in this study. Process ownership,
cap enforcement, independent node-local expiry, owner stop and crash/partition
rehearsal remain mandatory and unimplemented. Recency/TOD window selection was
redeclared before reading replacement fit/evaluation portions; no model scoring,
training, live access or earlier protected datasets. The "now" anchor does not
waive unbuilt safety gates. Tests must deny absent/naive/expired/partial windows
and preserve split separation; evidence is numerical, not source certification.

Latest23October scope B:24 attempts in two sessions supersedes60/four sessions.
Offline saved-export review uses post17October numeric metrics/metadata only,
with hashes and a prospectively declared eligibility rule. No network calls,
model loads/scores/fits or raw log/trace access. LAB2-DATA remains candidate
source/workload provenance, not certified healthy. CPU/memory dose spread and
headroom pass the numerical fit-only check; instrument resolution/actuator caps
and per-target RPC latency admission remain unverified. Stop-path gates stay open.

Expanded23October after authorized read-only kubectl inventory: proposed targets
are four single-replica services across worker1 and worker2. New acceptance:
global one-fault lease across both nodes; independent target-local expiry/owner
stop on each; per-service caps, identity and RPC selectors; denial of control-plane,
loadgenerator, Redis and observability targets. These controls are proposed, not
implemented or live-tested. Offline schedule checks cover60 attempts/four sessions.

23October revision: `docs/lab-second-system-run-sheet-20261023.md` replaces old
window hunting with fresh acquisition planning. The stdlib schedule printer
`scripts/prepare_lab_second_system.py` has no collection/injection capability.
Its self-check validates split/schedule arithmetic and explicit live denial;
this is not runtime safety or partition-proof evidence. Node supervisor/watchdog,
independent owner stop, backend binding and isolated rehearsal remain unimplemented
and block live approval. Historical target metadata was recovered from memory
and saved docs; no network revalidation or credential access occurred.

Scope: planning/source inspection only; see
`docs/lab-second-system-proposal-20261022.md`. No telemetry reads, model runs,
network probes, actuator runs, credential access or infrastructure changes.
Owner: Codex for offline artifacts/tests, user for lab operation and live approval.

| ID | Required acceptance before live execution | Current evidence/status |
| --- | --- | --- |
| LAB2-DATA | Approved aggregate-only provenance, unused post-16-Oct healthy portions, fit/calibration/evaluation separation | Proposed; actual coverage and eligibility unverified |
| LAB2-TARGET | Exact Pod/container/cgroup/peer scope, RBAC and cap enforcement, identity drift denial | Proposed; historical target only, no live validation |
| LAB2-STOP | Partition-safe120s expiry, independent owner cleanup, repeat-safe ownership checks, no broad deletion | Blocked pending exact actuator implementation/rehearsal; process cancellation alone insufficient |
| LAB2-SLI | Valid frontend histogram/error denominator/traffic support; stale or missing telemetry aborts | Proposed, no runtime proof |
| LAB2-LEARN | Fixed2% calibration, no evaluation learning, no inference refitting or candidate overwrite | Proposed; existing frozen evidence preserved |
| LAB2-RECOVER | Fault removal target<=30s, outer bound<60s, independent readback plus7 clean minutes | Untested acceptance targets; no recovery claim |

High-severity stop/cap/scope failures block arming. Retest with isolated synthetic
fixtures and an owner-controlled rehearsal; record actual evidence before
approval. No OS isolation, security certification or live resilience is claimed
by this documentation update. No new paid resources are proposed.
# 25 October dose-preparation checkpoint

Current scope is the approved lab aggregate learning supplement, offline dose
admission/model preparation, and the conditionally approved changed-helper
scratch rehearsal. Gate B/C/D remain unapproved. Earlier chronological entries
below retain their original status; current evidence is
`docs/lab-dose-readiness-20261025.md` and Gate A commit `58679b5`.

- Data: the explicit 4,200-point learning-only fetch excludes held-out healthy
  evaluation, logs and traces. Numerical admission reads only the 30-minute
  fit portion; synthetic tests mutate non-fit data to verify this separation.
- Scope: default full-dose arithmetic is preserved; low dose cannot falsify
  actual cgroup capacities. Wrong enum, capacity, PID/start identity, path,
  source hash or missing rehearsal proof denies arming.
- Gate B's default preview performs no network operation or model
  deserialization. Its execute flag is not owner approval. Exact service,
  node, Pod/container identity, 30-second duration, low CPU profile and fresh
  health are independently checked. No automatic retry or subsequent fault.
- UTC labels preserve sub-minute onset/removal and monotonic duration. Clock
  steps make labels unavailable rather than being rounded or silently fixed.
- Runtime update: the changed helper passed the required 12 scratch checks
  across both workers and both dose profiles. One SSH-timeout attempt aborted
  safely and is retained. Measured expiry and owner-stop bounds, kernel caps,
  PID/start identity, resident payload, repeat cleanup and UTC duration checks
  passed. See `docs/evidence/lab-dose-rehearsal-20261025/report.json`.
- Cleanup verified both workers clear, original lock idle and scratch Pods
  absent. The Gate B real-pack preview passed with network/subprocess denial,
  no output directory and no joblib import. Full gate: 2,247 passed, five
  skipped; all 424 tested Python source hashes still match.
- Clock recheck still denies live admission: both workers exceed the one-second
  laptop offset bound; worker1 also exceeded the two-second RTT bound on that
  read. No clock or limit changes. Gates B/C/D are unapproved. Actual Gate B,
  real-service recovery and the new history admission remain unexercised live;
  no enterprise compliance or kernel-hang guarantee is claimed.

## Gate B actual-worker result

After direct owner approval and current console/owner-stop confirmation,
Windows Time was started and resynchronized to its existing source. The first
no-time-data response was treated as failed despite exit zero; final success,
synchronized Windows status and strict worker clock bounds were verified
before fault admission. No peer/startup-type changes or VM clock edits.

One pinned low-CPU shippingservice episode ran once for 30.015 seconds and
expired normally. Kernel cap, unchanged recorded PID/start identity, zero
helper-worker OOM kills, cleanup and released global lock are verified.
The 421-second recovery watch passed 36 samples, including source freshness,
front-end p95/errors/traffic, readiness, target restart/OOM/identity, clear
worker inventories and original idle lock. No model learning/scoring or
counted attempt. Gates C/D remain unapproved. Evidence and measurement limits:
`docs/lab-gate-b-results-20261025.md` and its pinned raw receipts.
