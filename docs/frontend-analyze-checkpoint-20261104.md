# Analyze checkpoint, 4 November 2026

Stopped after Analyze. No merge, deployment, lab access, fault execution or 5 Nov scoring changes.

## Changes

- **Safety first, commit `fbc7030`:** review-table approval opens the queue's ARM dialog. Both paths refresh the queue before opening and confirming, match a scenario content fingerprint, and refuse changed/missing/ambiguous scenarios. The API carries the expected fingerprint; the orchestrator compares it before readiness/execution and retains the checked object instead of re-indexing a possibly replaced queue. Fault subtype parameters are included; readiness tags are excluded. Execution profile remains independently checked by the existing gate. Older API callers without the optional fingerprint remain compatible; no wider API/HALT qualification is claimed.
- **Isolated demo, commit `158f088`:** `VITE_CHAOSGEN_SYNTHETIC_DEMO=1` enables an in-memory UI registry and adapter under `web/src/demo/`. No `models/adaptive-registry.json`, saved model or real configuration is used. API calls and SSE cannot reach the backend in this mode. Success/refusal/error and explicit simulated fallback are labelled synthetic; export retains that label and `synthetic_demo=true`. See [run instructions](../web/README-synthetic-demo.md).
- **Analyze:** readable shared panel/button/state pieces, five-destination navigation, responsive shell, capture/result/export first, advanced live tools collapsed, pending approval count and working queue links, manual Library continuation, session-result provenance, one Model/Mode display, one refusal box, Retry and a plain pending-queue 409 explanation. ARM is scrollable on small screens, labelled as a dialog and keeps keyboard focus inside.

Approvals currently link to the existing queue on Analyze. Moving the queue to **Experiments > Approvals**, and implementing Library / Approvals / Run / History tabs, belongs to the next slice; no dead tab link was introduced. Overview, Experiments, Audit and Settings page implementations were not rebuilt. Existing routes remain available, including Catalog/Modules/Evaluation.

## Evidence and limits

- Frontend: **94 tests across 19 files passed**, plus TypeScript/Vite build. This includes confirmation without execution, changed-queue refusal, same-file Retry, 409 guidance, persistence/export and a demo-flag test asserting zero network calls and denied approval/HALT.
- Backend, isolated synthetic checks: **3 new identity tests**, **6 existing approval/pending API tests**, **19 capture-upload tests passed**. A first broader attempt hit a blocked kubectl/Docker setup probe; the boundary prevented it. The targeted rerun used the repository's existing external-tools-absent fixture. No live tool was admitted.
- Browser: **48 PNGs**, 390/768/1440px. Each width covers idle, loading, success, refusal, fallback, error, 409, queue empty/loading/error/stale, advanced execution profile and ARM confirmation. Separate flag-enabled screenshots cover synthetic success -> manual Library staging -> blocked readiness. Browser checks assert no backend traffic in demo mode, no page/main horizontal overflow, keyboard submit/focus, primary-button contrast >=4.5:1, one Model/Mode and one refusal alert. They cancel ARM, never submit a fault.
- Taste source lint: zero failures/warnings on the new primitives/capture. Hallmark static check: zero failures/reflex findings; one palette warning was reviewed against `web/tailwind.config.js` and `web/src/theme/tokens.css`, where zinc/cyan utilities already map to the project's theme variables. Playwright supplied the render checks; no Hallmark render-tier or complete accessibility/security audit is claimed.
- Codebase Memory search/coverage requests failed with **Transport closed** this turn; current source reads and executed tests supplied verification. No graph freshness claim is made for the new code.

Screenshots are local review artifacts outside Git:
`C:/Users/A/.codex/visualizations/2026/11/03/01a1a0be-4aca-7ab0-ad66-2d645e92c3e0/analyze-rebuild/`
Width folders contain the complete state matrix; `demo-390`, `demo-768`, `demo-1440` contain flag-enabled examples. They use invented data, not real model inference or backend connectivity.

**Advisor/demo statement:** capture first, then manually stage a Library scenario and stop at pending/blocked readiness. A pending entry blocks capture with 409. Later states are synthetic illustrations only. Web Approve & run/HALT is not qualified for the real lab; use only the separately qualified command-line workflow under its own authorization. These fixtures add no real-model selection or end-to-end resilience evidence. Real server configuration, SSE, infrastructure availability and model inference remain unverified.
