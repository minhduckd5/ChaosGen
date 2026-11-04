# Experiments checkpoint — 4 November 2026

Frontend only, on `frontend-rework`. Stop here for review before Overview. No merge, lab changes, scoring, mask work, protocol approval or real execution.

## What changed

- Polish commit `6b18539`: readable shared top bar, consistent names, clear capture mode, metadata wrapping, fewer repeated labels and stale-data timestamps. This slice also distinguishes unavailable history from an empty history in the top bar.
- Experiments owns Library / Approvals / Run / History, with URL and keyboard navigation (`web/src/pages/ExperimentsPage.tsx:246`). The old `/catalog` route redirects to Library (`web/src/App.tsx:24`). Library staging opens Approvals (`web/src/pages/CatalogPage.tsx:60`).
- The existing queue/ARM implementation moved into `PendingApprovals`; Analyze hands off by fingerprint (`web/src/pages/TelemetryAdvisorPage.tsx:629`). Opening and confirming both re-read the queue, match the fingerprint and check readiness; changed identity/profile refuses clearly (`web/src/components/PendingApprovals.tsx:51`). There is one queue/ARM implementation, sharing the existing query cache.
- `api.approvePending` requires a valid 64-character fingerprint at runtime before any request (`web/src/lib/api.ts:99`). Backend gates are unchanged. Direct authoring/JSON now requires an armed confirmation too; HALT keeps its armed confirmation (`web/src/pages/ExperimentsPage.tsx:647`, `:673`).
- Library, approvals, run status/output and history use the existing loading/error/stale feedback. Idle output says “No active run”; failed history does not show an empty history (`web/src/pages/ExperimentsPage.tsx:430`, `:501`). Pending count appears in navigation and the page header, not the queue heading. The UI explicitly says web approval/HALT is unqualified for the real lab.
- Taste and Hallmark app-screen guidance was applied within the accepted palette, typography and component system: readable controls, honest data states, quiet tabs, visible confirmation and responsive layouts. No new theme or dependencies.

## Fingerprint compatibility left outside the web client

| Caller | Evidence | Status |
|---|---|---|
| CLI | `chaosgen/cli.py:1310` | Calls `approve_and_run(i)` without fingerprint. Unchanged. |
| Desktop GUI | `chaosgen/gui/controller.py:342`, `:345`; `chaosgen/gui/views/advisor_view.py:1770` | Passes an index only. Unchanged. |
| Legacy HTTP clients | `chaosgen/api/routes/pending.py:113`, `:125` | Optional query remains compatible; omission still uses index-only approval. External callers unknown. |
| Existing tests | `tests/test_api_sidecar.py:178`, `:303`; `tests/test_ms_q0_pin_infra.py:126`, `:143` | Exercise legacy omission. Retained. |

This is a bounded source check excluding lab code. The earlier trace also identified `chaosgen/lab/pr5_live.py:347` as a legacy omission; it was not reopened or changed for this frontend round. Making the backend argument universally mandatory requires a separate caller migration. A fingerprint guards identity; it is not authorization or real-lab qualification.

## Verification

- `npm run build`: passed (TypeScript + Vite).
- `npm test`: **103 tests, 21 files, all passed**; none skipped or deleted. Existing Analyze-to-ARM and changed-queue refusal tests now exercise the moved component. New tests cover Library handoff, keyboard tabs, failed history, direct confirmation, HALT cancellation and invalid fingerprints with zero fetches.
- Standalone browser harness: 390 / 768 / 1440px; Library content/empty/loading/error; approvals empty/loading/error/stale timestamp/ARM; run idle/loading/error/synthetic output/direct confirmation/HALT confirmation; history content/empty/loading/error. Both document and main scroll widths checked. Approve/run/HALT dialogs are cancelled; mutating execution endpoints abort if accidentally requested. All responses are invented and intercepted; no backend is started.
- Separate flag-enabled demo checks: synthetic capture success/export -> manual Library staging -> blocked readiness. Zero backend traffic, `synthetic_demo=true` in export, disabled approval. Flag-off checks use intercepted invented responses, with demo examples/banner absent; they do not prove real connectivity or inference.
- Codebase Memory initially failed with transport errors. Final exact-path coverage recovered, but the indexed main repository lacks the new approval component, capture panel and demo adapter; metadata matches elsewhere are only best-effort. Current worktree source reads and executed tests provide the implementation evidence; no complete/fresh graph claim.

Screenshots are local, outside Git, under:
`C:/Users/A/.codex/visualizations/2026/11/03/01a1a0be-4aca-7ab0-ad66-2d645e92c3e0/experiments-rebuild/`

`SCREENSHOTS.md` indexes viewport and full panel images. No screenshots are embedded in the chat. These are synthetic UI checks, not backend end-to-end or resilience evidence. Stale E2E setup, real configuration, real-target approval/HALT and a full accessibility/security audit were not run. Overview remains for the next approved slice; Audit and Settings received only shared chrome.
