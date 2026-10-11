# Full-repository Python synthetic verification

This tracked harness runs every collected Python test under `tests` with the
repository's unchanged `pytest.ini`: `--cov=chaosgen`, terminal missing-line report
and `--cov-fail-under=70`. Target subsets and collection-only runs do not satisfy
this gate. Browser, Helm subprocess and real environment acceptance remain separate.

Launch in a clean Git checkout from an existing Python 3.12 runtime:

```powershell
& 'H:/Project/AIO-Chaos-Tool/.venv/Scripts/python.exe' -I -S scripts/verify_repository_synthetic.py --dependencies 'H:/Project/AIO-Chaos-Tool/.venv/Lib/site-packages' --dependencies 'C:/Users/A/AppData/Roaming/Python/Python312/site-packages'
```

The paths above name installed library directories, not installation requests.
The runner disables site startup, `.pth` execution and automatic pytest plugin
loading, then explicitly loads the installed coverage plugin. If the required
plugin is absent, retain the failure and report a blocker; do not install it.
`--collect-only` and `--diagnostic-maxfail` are diagnostic options; their receipts
always mark `full_gate_passed=false`.

Each run gets a fresh `scratch/repo-synthetic-*` directory, sanitized environment,
temporary home/config/cache, audit store, coverage data and pytest base directory.
Keep failed runs. The code is tracked; these generated run outputs are intentionally
ignored and require separate evidence backup from Git history. Output has an 8 MiB
cap. Receipts record result counts, skips, denied operation categories, runtime,
source byte hashes and coverage. Bind the final clean commit with an external Git
metadata receipt; the in-process guard never launches Git or reads `.git` contents.

## Boundary and limits

Python socket audit events are denied, including DNS and socket creation. ASGI
TestClient runs in memory using a polling selector for cross-thread wakeups; this
does not test OS socket/selector semantics or a deployed server. Local hostname
reporting is replaced with the constant `synthetic-host`. Network integration under
`tests/environments` is explicitly skipped, never run against a local/lab server.

All ordinary Python writes/renames/deletions are confined to that run directory.
SQLite permits memory or a generated path. Reads allow source, installed runtimes
and explicitly registered invented fixtures; copied lab exports, holdout, secret
files and unknown fixture data are denied. Credential-shaped temporary fixtures
may only be read after creation by the harness. Export-loader tests generate new
invented metrics/logs instead of reading an old export copy; the real-export
integration case is always explicitly skipped. Advisor's existing invented
fixture is now tracked at `tests/fixtures/advisor/eligible-synthetic.json`.
CTK parser/catalog/verdict tests receive invented journal records generated from
source in their own temporary paths; existing journal JSON copies are not read.
Per-test config paths are reset to avoid leakage from tests reloading config modules.
Only the exact legacy `kubectl version --client` and `docker version` probes have
an absent-tool fixture (`FileNotFoundError`); native tool availability is unproved.
AnyIO's pytest plugin is explicitly loaded with the asyncio fixture backend.

The existing source-only PR4/PR5 YAML scenarios and Cart proto were dependencies
hidden by ignore rules in the original checkout. Their exact reviewed text is
tracked here under `architecture/phase2`; no scenario command is executed. Other
fixed output-path tests now use generated temporary paths, and native backend tests
mock their client factory rather than relying on a workstation kubeconfig.
API approval fixtures provide explicit invented readiness/RBAC and one-pod inventory;
audit effect fixtures satisfy the config-file existence check with a generated empty
Kubernetes Config that is never loaded. Approval lifecycle tests stop at FSM entry,
while separate effect tests retain their mocked failure/no-target/timeout results.
The orphan ledger uses generated working directories. Production authorization,
lock, effect and cleanup algorithms are unchanged.

Arbitrary subprocesses, shell commands and Helm execution are denied. The sole
process exception is the exact runner `--lock-child` command, same interpreter,
`-I -S`, generated run/lock/ready paths. Its child installs the same boundary and
checks DNS denial before acquiring the real Windows kernel lock. Parent tests
check contention, kill the owned child, reap it and reacquire the lock. Native
`CreateFileW` in `atomic_io` is wrapped with the generated-path check; lock behavior
itself is unchanged. This is a reviewed development harness, **not an OS sandbox**:
Python audit hooks cannot constrain arbitrary malicious native code or guarantee
kernel isolation. Only inspected source and existing libraries are admitted.

## Required lock regression coverage

The full suite includes kernel owner death, live legacy handle contention,
non-inheritable descriptors, failed fd transfer, write/truncate failure cleanup,
40 concurrent JSONL writers, torn-tail reading and replace/read retries. Shared
callers remain in the suite: promoted store/catalog, audit, demo journal/orphan
handling, baseline attestation, lab capture and demo consumer/retry audit.
These cases establish local synthetic behavior; they do not prove A1 cleanup Z.

Boundary tests reject DNS/socket events, unknown data, credentials, SQLite escape,
rename/write escape, arbitrary children and native lock paths before external
access. Full evidence must include all skips and failures plus coverage rather than
only this target list. No source/config/coverage exclusion is added to raise coverage.

## Scope, hypothesis and recovery

Hypothesis: without inherited credentials and with deny checks, existing software
tests use generated data while external reads/writes/network are rejected. Negative
fixtures and the real owned lock child check this locally. The operator retains
browser verification, backups, true source metadata, attestation and A1 stop duties.

Blast radius is the new local worktree and generated synthetic run directories;
no cluster, .220, loadgenerator, scheduler, model or LLM is contacted. Stop only
the owned test runner/child if blocked; keep its evidence. Restore local source by
reverting the harness commit in this branch after reviewing later commits. This
operation has no deployed rollback or measured <60-second service recovery claim.
Freeze and unsigned amendments/H1–H5 are unchanged.

## Advisor byte identity

The previously reviewed LF file remains at
`C:/Users/A/.codex/worktrees/lab-domain-offline/AIO-Chaos-Tool/web/demo-offline/advisor.html`
with SHA256 `02a745bb0294b082fe0af293060f4eb6aa337488cff9ea36c7aaa2ef68385608`.
The new worktree's clean checkout uses Git `core.autocrlf=true`, yielding CRLF
bytes and SHA256 `56d35896727d652b3a902a0a030124eed58e812c2240cc556be160dadbd8245b`.
It is the same committed text but a different byte artifact. Owner browser evidence
must bind the exact file opened; use the former path for the existing reviewed hash.
No browser/export result or H4 acceptance has been supplied yet.
