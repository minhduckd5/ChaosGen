# Frontend plan for review

Production-style capstone prototype, not production-ready. Analyze and Experiments accepted; Overview, legacy-approval audit note and isolated read-only real-backend smoke implemented. Frontend work stopped; no merge. [Workflow trace](frontend-loop-trace-20261104.md), [Analyze evidence](frontend-analyze-checkpoint-20261104.md), [Experiments evidence](frontend-experiments-checkpoint-20261104.md), [Overview/smoke evidence](frontend-overview-checkpoint-20261104.md). Scoring, masks and lab work remain excluded; Audit and Settings received no further work.

**Main flow**
1. Analyze a declared synthetic capture (Adaptive, then explicit current-model fallback after refusal), or choose Live analysis to generate scenarios. Never silently fit, substitute or promote.
2. Review/export evidence, mode, model, reason, coverage, filename and time. Capture creates no scenarios: offer a manual Library link; live-generated scenarios enter Approvals when available.
3. Follow the pending count to Approvals; review target/readiness, explicitly Approve & run, then monitor Run/HALT and read History/verdict in Overview. Approval currently starts execution.

**Demo navigation and page decisions**

| Purpose | Destination and treatment | Why |
|---|---|---|
| Analyze | Telemetry becomes Analyze: rebuild layout, reuse jobs/results. | Prioritize the analysis task. |
| Review | Dashboard becomes Overview: full treatment. | Reconcile outcomes with Experiments. |
| Review | Audit: shared components only. | Keep its existing workflow. |
| Run | Experiments: full treatment; Library, Approvals, Run, History tabs. | Separate safety review from authoring. |
| Run | Merge Catalog into Library. | Stage beside approvals. |
| Settings | Shared components only; Modules gets a secondary link. | Defer inventory merge; no Modules main nav. |
| Review | Merge Evaluation into Overview. | Operational verdict, not model alignment. |

Five destinations: Analyze, Overview, Audit, Experiments, Settings. Pending badge/links on Analyze and in nav lead to Experiments > Approvals; failed reads never mean zero. Hide Notifications/Serverless stubs; redirect old URLs.

**Names**
- View filter scopes display; Execution profile persists execution selection. Never simply “active”.
- Adaptive capture selects approved bundles. Selected model / dynamic fit names live analysis; capture fallback uses a compatible configured saved model without fitting.
- LLM provider advises; anomaly model detects. Operational verdict describes experiment outcomes.

**Design basics**
One token palette: warm canvas #FAF9F5, white panels, ink #141413, rust #9A4632, semantic success/warning/error colours. Neutral navigation, quiet borders, no ornamental KPI tiles; preserve theme contrast. Existing sans-serif stack: body 16px, sentence-case labels/helpers 14px, titles 24/20px; monospace for IDs/code only. Spacing 4/8/12/16/24/32px. One primary button style; never communicate through colour alone. Motion only for feedback, respecting reduced motion.

Share layout, panel/card, button variants, table, badge, field, confirm dialog, state block, result + model-decision view. Keep React/Tailwind/helpers. Taste/Hallmark app guidance informs hierarchy and honest evidence.

**Analyze layout**
Capture/result/decision/export first, with a visible Live analysis entry for the scenario workflow. Group ingest/options/Execution profile/lab mesh under **Live tools (advanced)**. Keep pending approvals visible and linked. Output collapses beside its job; progress/errors stay visible. Merge refusal boxes, show Model/Mode once, add Retry for failed capture requests. Every scenario approval must open the armed confirmation against the current queue, never execute directly from a cached review row.

**Order and acceptance**
Order: shared pieces -> Analyze -> Experiments -> Overview -> rest. **Stop after Analyze:** show all states at 390/768/1440px for review. Audit/Settings later get component swaps only. No extra polish.

Distinguish loading/failed/empty/stale from success; label last-good data. Check keyboard/focus, 44px targets, WCAG AA contrast and action feedback. Confirm Run/HALT; preserve readiness/HITL. Demo uses an explicit flag and isolated UI-only synthetic registry; real registry/config remain unchanged. No real model choice or web execution qualification is claimed. Verify real demo SSE separately.

Preserve API contracts/helpers and safety gates. Update tests, never delete them; isolated synthetic fixtures only, no old mutating E2E setup against real targets. Defer dialog consolidation/operator state. Leave lab files/5 Nov healthy-window scoring untouched. Merge once after redesign; resolve snapshot/history then. No merge/cherry-pick now.
