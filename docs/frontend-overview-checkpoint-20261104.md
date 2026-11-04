# Overview and read-only backend checkpoint — 4 November 2026

Frontend round finished; no merge. Audit/Settings page code, lab files, scoring and masks were not changed. No screenshots were generated this round.

## Changes

- Overview embeds Evaluation's operational verdict with its claim, rationale, checks, improvement guidance, evidence metadata and raw record. One query/component replaces the separate one-line summary (`web/src/pages/DashboardPage.tsx:466`, `web/src/pages/EvaluationPage.tsx:22`). `/evaluation` redirects to `/#operational-verdict` (`web/src/App.tsx:25`). Existing verdict tests remain.
- Overview and Experiments use `runOutcome` / `countRunOutcomes` (`web/src/lib/runOutcome.ts:5`, `web/src/pages/DashboardPage.tsx:142`, `web/src/pages/ExperimentsPage.tsx:183`). Each run belongs to one category: running first; halted flag/HALTED/ABORTED next; PASS/PASSED/SUCCESS, FAIL/FAILED/FAILURE, PARTIAL, otherwise unknown. Rollback alone is not inferred as failure or HALT. A halted failure is counted as halted, not both. Counts still reflect each page's displayed scope. Experiments includes an Unknown filter. The outcome strip uses uniform heights instead of magnitudes fabricated from run-ID length.
- Shared query feedback distinguishes loading, failed, empty and stale data; cached history and verdict stay visible with timestamps after failed refresh. The full verdict uses the shared panel/button/empty-state pieces and accepted typography. Overview's HALT is disabled when no active run is known and keeps its armed confirmation. Approval links now go to Experiments > Approvals.
- `approve_and_run` emits `approval_identity_unchecked` whenever the fingerprint is omitted, before validating the queue (`chaosgen/orchestrator.py:2118`). It uses the existing best-effort audit mechanism; audit failure does not change execution behavior. Like other audit events, persistence requires a configured operator and writable audit store. The note is not attached to a prior run and is excluded from run-history resolution (`chaosgen/storage/run_resolver.py:39`), preventing phantom runs. CLI/desktop/legacy HTTP/lab callers remain unchanged.

**Thesis limitation wording:** The scenario fingerprint protects scenario identity across queue changes. It is not authorization, does not replace backend execution/readiness gates, and does not qualify web approval or HALT for real-lab use. Legacy callers can still omit it; the new audit note records that omission when audit persistence is available.

## Checks

- Frontend build passed; **117 tests across 22 files passed**, none skipped or deleted. Added classifier aliases/exclusivity tests and loading/stale regressions. Existing verdict and safety checks retained.
- **36 targeted backend tests passed**, zero failed/skipped/errors: approval audit, pending identity, audit sequences, run resolver. The diagnostic command exits 1 because package-wide coverage is **16.28%**, below the unchanged **70%** gate. This was a targeted run, not a full backend suite or a passing coverage gate. Evidence: `scratch/repo-synthetic-u3i5whqp/verification.json`. Earlier setup attempts failed from an absent target/dependency/plugin; none count as verification passes.
- Codebase Memory supplied discovery and call relationships, with coverage checks. Its index points to the main checkout and returned an older approval signature; the new helper is absent. Current worktree source and tests supplied final verification. No fresh/complete graph claim.

## Real backend smoke test

Executed the real FastAPI factory, orchestrator and built frontend, with no fabricated API responses:

```powershell
python -I -S scripts/frontend_readonly_smoke.py --dependencies H:/Project/AIO-Chaos-Tool/.venv/Lib/site-packages
# In a second shell, use the ephemeral loopback URL printed by that command:
node web/scripts/frontend-readonly-smoke.mjs http://127.0.0.1:51326
```

The displayed URL is this completed run's address, not a persistent service. The smoke backend was stopped afterward. The separately requested Vite dev server was not intentionally stopped.

- Fresh config: `C:/Users/A/AppData/Local/Temp/chaosgen-frontend-readonly-84x_yvaa/appdata/chaosgen/`. No real AppData settings, credentials, histories, registries or telemetry were loaded. A technology-only Kubernetes hint avoids environment auto-detection; no kubeconfig, context, connection profile, Prometheus or Loki endpoint is configured. The API reports no execution profile, no model and telemetry readiness false.
- `-I -S` excludes user startup; the harness clears inherited configuration, precreates the temporary config to avoid legacy migration, changes cwd to the temporary directory, restricts file access using the existing source/synthetic boundary, denies subprocesses and outbound socket connects, and binds only ephemeral loopback. These are development guards, not an OS sandbox.
- Server middleware permits HTTP **GET only** and an explicit API read list. Approve, run and HALT are excluded; GET checks of those URLs return 405 before their handlers. Browser-side non-GET requests are aborted too. **69 recorded server requests were all GET**. No execution request reached an execution handler. The receipt records one denied socket bind and 22 denied subprocess attempts from runtime/status probing; no process was launched by those attempts. Module availability remains unverified.

| Check | Real result |
|---|---|
| Health, status, masked settings, telemetry readiness | 200 JSON; idle, no saved execution profile/model/endpoints |
| History and pending queue | 200 JSON, empty; both pages rendered their empty states |
| Top bar/event stream | Browser displayed `Events: live` from real SSE |
| Operational verdict | Expected 404 with no saved verdict; Overview rendered “No chaos outcome yet.” |
| `/evaluation` | Browser redirected to Overview's verdict anchor |
| Approve, direct run, HALT URLs | GET returned 405 from the smoke boundary; mutating requests blocked, never executed |
| Selected capture model guard | Real direct call raised **422: “No current anomaly model is configured. No analysis was run.”** |
| Capture HTTP request | No POST sent. GET on the POST-only capture URL returns 200 SPA HTML via the existing fallback, not an analysis response |

Capture's selected-mode refusal was verified by calling `_current_capture_model` under this empty config, **not by an HTTP upload**. GET-only cannot exercise the POST-only capture contract. Adaptive selection, capture upload/parsing and real model inference remain unverified by this smoke test. The browser's automatic telemetry-check POST and external font requests were blocked; Prometheus/Loki connectivity was not probed. No old E2E setup, target collection, fault injection, approval or HALT was run.

Retained local receipt: `C:/Users/A/AppData/Local/Temp/chaosgen-frontend-readonly-84x_yvaa/receipt.json`. It records read requests, guard denials and the direct capture refusal. The Node smoke command's successful assertions cover the browser rendering/redirect/SSE checks. No complete accessibility/security audit, full backend coverage pass or real-lab execution qualification is claimed.
