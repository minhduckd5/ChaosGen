# Frontend plan for review

Production-style capstone prototype, not production-ready. Proposal only; redesign waits for approval.

**Main flow**
1. Upload a declared synthetic lab capture and confirm its provenance.
2. Use Adaptive capture; after refusal, explicitly Run with current model on the same file. No silent fitting, substitution or promotion; incompatible models refuse.
3. Review the result, mode, model, reason and coverage; export that evidence with filename and time. Keep the adaptive refusal visible after fallback.

**Demo navigation and page decisions**

| Purpose | Destination and treatment | Why |
|---|---|---|
| Analyze | Telemetry becomes Analyze: rebuild its layout, reuse tested jobs/results. | One capture task must lead instead of eight equally weighted panels. |
| Review | Dashboard becomes Overview: patch with shared blocks and one outcome-count rule. | Keep useful status/history; reconcile counts with Experiments. |
| Review | Audit: patch filters, table and query states. | Existing review/export wiring is useful. |
| Run | Experiments: patch authoring, approvals, active run and history. | Preserve execution safeguards and make the next action clear. |
| Run | Catalog becomes a Scenario library tab inside Experiments. | Browse and stage beside the approval workflow; remove its separate nav link. |
| Settings | Settings: patch forms and rails; move Modules inventory here under Connections. | Inventory supports connection setup; Modules needs no standalone page. |
| Review | Merge Evaluation's operational verdict into Overview; hide its separate nav. | It describes chaos outcomes, not anomaly-model alignment. |

Five destinations: Analyze, Overview, Audit, Experiments, Settings. Hide Notifications/Serverless stub rails. Redirect useful old URLs.

**Names**
- View filter scopes what is displayed; Execution profile is the persisted execution selection. Never call either simply “active”.
- Adaptive capture selects an approved registered bundle. Selected model / dynamic fit names advanced live analysis; capture fallback says Selected model and uses a compatible configured saved model without fitting.
- LLM provider generates advice; anomaly model detects anomalies. Operational verdict describes experiment outcomes, separately from model selection.

**Design basics**
One token palette: warm canvas #FAF9F5, white panels, ink #141413, rust #9A4632, semantic success/warning/error colours. Neutral navigation, quiet borders, no ornamental KPI tiles; preserve theme contrast. Existing sans-serif stack: body 16px, sentence-case labels/helpers 14px, titles 24/20px; monospace for IDs/code only. Spacing 4/8/12/16/24/32px. One primary button style; never communicate through colour alone. Motion only for feedback, respecting reduced motion.

Share layout, panel/card, primary/secondary/danger buttons, table, badge, field, confirm dialog, loading/failed/empty/stale block, and result + model-decision view. Keep React, Tailwind and helpers. Taste/Hallmark app-screen guidance informs hierarchy and honest data; capture evidence leads, without a decorative hero.

**Analyze layout**
Capture first, then result, decision and export. Group live tools, ingest, options, Execution profile and lab mesh under **Live tools (advanced)**. Approvals belong in Run, linked from staged scenarios. Output collapses beside its job; progress/errors stay visible.

**Order and acceptance**
Order: shared pieces, Telemetry, Dashboard, then Experiments/library, Audit, Settings/inventory and verdict integration. Every data region distinguishes loading/failed/empty/stale from success; failed refresh retains labelled last-good data. Check 390/768/1440px layouts, keyboard/focus, 44px targets, WCAG AA contrast and action feedback. Confirm Run/HALT; preserve readiness and HITL gates. No stub navigation or invented metrics. Label synthetic captures/bundles/screenshots. Verify real demo SSE separately; mocked screenshots cannot prove connectivity.

Preserve API helpers/contracts, backend semantics, HITL, HALT, confirmations and readiness. Update tests, never delete them; use isolated synthetic fixtures, never old mutating E2E setup against real targets. Defer dialog consolidation/shared operator state. Leave lab files and 5 Nov healthy-window scoring untouched. Merge once after the approved redesign, resolving snapshot/history integration then; no merge or cherry-pick now.
