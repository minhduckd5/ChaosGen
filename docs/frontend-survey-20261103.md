# ChaosGen frontend survey — 3 November 2026

**Review first:** [inconsistencies](#4-inconsistencies), then [cleanup order](#6-smallest-cleanup-steps-biggest-win-first).

Baseline: `frontend-rework` at `bf4a2f506c824f43cc595ee43427c15b4ca050a4`, identical to the fetched `origin/feat/api-layer-explore`. Its commit message records a source-only snapshot of local feat's adaptive backend and capture UI. Local feat's private lab-history commits were not pushed. The initial push mistakenly published a reference to the workspace's `codex/lab-domain-backend-offline` at `f0df518`; it introduced zero commits not already reachable remotely. No application, lab, scoring, configuration or model files were changed for this survey.

Method: Codebase Memory project `ChaosGen-frontend-survey`, moderate index completed `2026-11-03T09:34:50Z`; symbol searches, imports query, caller/callee traces, snippets, then exact source reads. Coverage checked for every cited source. No recorded gaps in the 49-path coverage check; an additional GuidedSignalsPanel coverage request failed because the MCP transport closed, so its cited lines were checked directly. Frontend tests and `web/e2e` were excluded from the index, so cited test evidence was read directly. JSX and callback references are incomplete in the graph: even `App` has zero recorded callers. Zero degree therefore does **not** prove dead code.

This is a static survey. “Wired” means the UI request reaches an implemented handler in source, not a successful live run. No server, provider, capture, registry, saved secret or lab data was opened. No tests were executed. Any unverified runtime conclusion is marked **guess** or explicitly unknown; proposals are labeled as proposals.

## 1. Page and route map

All routes are declared in `web/src/App.tsx:19–29`.

| Route | Page and purpose | Evidence |
|---|---|---|
| `/` | Dashboard: operation status, scoped history/backlog, HALT. | `web/src/App.tsx:20`; `web/src/pages/DashboardPage.tsx:63–120` |
| `/dashboard` | Alias for the same Dashboard. | `web/src/App.tsx:21` |
| `/telemetry` | Telemetry & Advisor: capture analysis, live analysis, review and HITL approval. | `web/src/App.tsx:22`; `web/src/pages/TelemetryAdvisorPage.tsx:532–755` |
| `/catalog` | Browse/filter scenarios and stage them for approval. | `web/src/App.tsx:23`; `web/src/pages/CatalogPage.tsx:35–95` |
| `/experiments` | Author/directly execute experiments, view active log and history, HALT. | `web/src/App.tsx:24`; `web/src/pages/ExperimentsPage.tsx:65–163` |
| `/modules` | Integration inventory and available actions. | `web/src/App.tsx:25`; `web/src/pages/ModulesPage.tsx:12–41` |
| `/audit` | Filter/export recent audit events and compare narrative with run facts. | `web/src/App.tsx:26`; `web/src/pages/AuditPage.tsx:35–168` |
| `/evaluation` | Latest persisted operational verdict and verification checks. | `web/src/App.tsx:27`; `web/src/pages/EvaluationPage.tsx:21–33,108–146` |
| `/settings` | Browser session, Lab Profile, telemetry, AI, policy, maintenance and connection profiles. | `web/src/App.tsx:28`; `web/src/pages/SettingsPage.tsx:35–44,628–1814` |
| Any other path | Redirect to `/`, replacing the history entry. | `web/src/App.tsx:29` |

Settings rails and its driver tabs are local UI state, not separate routes (`web/src/pages/SettingsPage.tsx:406,421`). Chat and events are shared drawers, not pages (`web/src/components/AppShell.tsx:11–14,37–46`).

## 2. What each page owns

Shared by every page: `QueryClientProvider` above `App`; `InfraProvider`; `AppShell` containing `TopBar`, `Sidebar`, a route error boundary/outlet, `AIChatDrawer`, and `EventDrawer` (`web/src/main.tsx:12–18`; `web/src/App.tsx:16–19`; `web/src/components/AppShell.tsx:18–46`). Queries use a five-second stale time, ten-minute garbage collection and bounded retries; 4xx errors are not retried (`web/src/lib/queryClient.ts:3–15`).

### Components, calls and state

Paths below use `/v1` unless `/health` is written. API helper-to-path definitions: `web/src/lib/api.ts:84–364`.

| Page | Components below the shared shell | Backend calls | State location and evidence |
|---|---|---|---|
| Dashboard | Inline panels, `ConfirmDialog`. | GET `status`, `/health`, `telemetry/ready`, `pending`, `experiments/history`, `verdict/last`, `settings`; POST `halt?target_scope=…`. | Query cache for responses; InfraContext/sessionStorage for display filter; local HALT dialog. `web/src/pages/DashboardPage.tsx:58–120,554–570`; `web/src/context/InfraContext.tsx:27–55`. |
| Telemetry | `CaptureAnalyzePanel`; `GuidedSignalsPanel`; `TelemetryAnalysisOptions`; `LabMeshPanel`; two `TelemetryReviewPanel` placements, each with `AnomalyTimelineGraph`; `ConfirmDialog`; `TelemetryOutputLog`; inline Arm modal. | GET `settings`, `ml-models`, `pending`, `telemetry/analyze/progress`; PUT `settings`; POST `telemetry/check`, `telemetry/guided-discover`, `telemetry/analyze?force=…`, `telemetry/analyze-capture`, `ai/check`, `pending/{index}/approve`, `pending/{index}/reject`, `pending/reject-all`; child mesh panel GET `lab/mesh`, POST `lab/mesh/prepare`, `lab/mesh/teardown`. | Selected/live job, review and output in QueryClient; inputs/discovery/Arm local. Capture file, confirmation and mutation result are local to its child. `web/src/pages/TelemetryAdvisorPage.tsx:81–167,199–258,318–415,532–924`; `web/src/components/CaptureAnalyzePanel.tsx:8–14`; `web/src/components/LabMeshPanel.tsx:13–31`; `web/src/components/TelemetryReviewPanel.tsx:197`. |
| Catalog | Inline filters, cards and custom replacement modal. | GET `catalog`; POST `catalog/{name}/queue?force=…`. | Query cache; local filter/sort/search, per-card target overrides, feedback and replacement intent. `web/src/pages/CatalogPage.tsx:14–69,292–330`. |
| Experiments | Inline authoring form, direct JSON hatch, active-log/history panels; `ConfirmDialog`. | GET `settings`, `status`, `runs/active/log`, `experiments/history`; PUT `settings` when changing the form's execution profile; POST `experiments/run`, `halt?target_scope=…`. | Query cache; local form, JSON draft, outcome filter/dialog/errors; context selection used for HALT. `web/src/pages/ExperimentsPage.tsx:24–163,346–366`. |
| Modules | Inline inventory table and detail panel. | GET `modules`. | Query cache plus local selected module; first module is the default. `web/src/pages/ModulesPage.tsx:12–23,43–103`. |
| Audit | `PeekPanel` containing `NarrativeVsFactsDiff`; inline filters/table/export buttons. | GET `audit/summary`, `audit/recent?limit=200`, `experiments/history`, `verdict/last`; downloads are browser Blob exports. | Query cache; local selected event and four filters; facts joined by run ID. `web/src/pages/AuditPage.tsx:35–168,372–444`. |
| Evaluation | Inline verdict/check panels and raw-record details. | GET `verdict/last`, including manual refresh. | Query cache; derived display/check counts, no editable model state. `web/src/pages/EvaluationPage.tsx:21–33,46–65,149–153`. |
| Settings | `ThemePicker`, `ConfirmDialog`, local `ConnectField`, inline rails/profile forms. | GET/PUT `settings`; GET/PUT `secrets` (GET enabled on AI rail); POST `ai/check`, `orphan-sweep?older_than_seconds=3600`, `connect/{kubernetes,docker,broker,toxiproxy,host}/test`. | Query cache copied to local form/drafts; local rail/messages. Browser operator in localStorage, gateway credential in sessionStorage. Theme is browser-persisted. `web/src/pages/SettingsPage.tsx:382–459,461–561,636–638,1831–1840`; `web/src/main.tsx:10`. No actual secret values were read. |

Shared-shell traffic adds GET `status`, `experiments/history`, `pending`; POST `telemetry/check` every 15 seconds; GET SSE `events/stream`. Chat submits POST `chat`; action cards POST `chat/queue-action?force=false`. Shell drawer toggles and chat turns are local; events are a bounded 50-item hook buffer (`web/src/components/TopBar.tsx:35–50`; `web/src/components/Sidebar.tsx:24–30`; `web/src/hooks/useEventStream.ts:16–64`; `web/src/components/AIChatDrawer.tsx:18–59`; `web/src/components/ActionCard.tsx:46–57`; `web/src/lib/api.ts:282–325`).

### Loading, error and empty states

| Page | Implemented behavior | Evidence |
|---|---|---|
| Dashboard | Most reads discard loading/error flags; absent responses become idle, zero counts or missing values. Explicit no-profile/no-history panels exist. HALT uses browser alerts. | `web/src/pages/DashboardPage.tsx:63–120,123–149,244–249,303–307` |
| Telemetry | Capture has disabled submit, pending status, size/provenance checks, refusal/error and result panels. Older analysis has progress, error/success and 409 replacement UI; pending queue has loading/empty UI but no query-error branch. Individual reject mutations have no error UI. | `web/src/components/CaptureAnalyzePanel.tsx:26–66`; `web/src/pages/TelemetryAdvisorPage.tsx:161–178,238–255,637–765` |
| Catalog | Loading and filtered-empty panels. Read errors become an empty scenario list; queue errors use alert or the 409 modal. | `web/src/pages/CatalogPage.tsx:35–40,59–68,183–190` |
| Experiments | History loading/empty panels and local execution/JSON errors; HALT alerts. Status/log/history read errors have no separate display. | `web/src/pages/ExperimentsPage.tsx:94–161,423,525–533` |
| Modules | Explicit loading and error text; empty inventory leaves an empty table plus “Select a module.” | `web/src/pages/ModulesPage.tsx:38–43,53–83,93–103` |
| Audit | Loading and filtered-empty table. Failed reads fall back to empty events/zero summary; no read-error branch. | `web/src/pages/AuditPage.tsx:83–116,304–309` |
| Evaluation | Loading, distinct 404 “No chaos outcome yet,” other errors, refresh, and missing-check/guidance messages. | `web/src/pages/EvaluationPage.tsx:33,46–65,99–104,130–132` |
| Settings | Loading panel; save/probe/AI/secret-operation messages; sweep errors use alert. Failed initial settings/secrets reads have no dedicated error branch. | `web/src/pages/SettingsPage.tsx:433–459,461–526,592–595,675–678` |

The shared boundary handles thrown rendering errors, not every rejected query: queries do not set `throwOnError` (`web/src/components/QueryErrorBoundary.tsx:20–25,34–62`; `web/src/lib/queryClient.ts:3–16`).

## 3. Working, partial, stubbed and unused

| Status | Feature | Source evidence and limit |
|---|---|---|
| Wired through backend; live success unknown | Capture → validation → adaptive registry selection → frozen scoring → result. | `web/src/lib/api.ts:85–90` → `chaosgen/api/routes/telemetry.py:82–121,297–340,365–407` → `chaosgen/gui/analysis_pipeline.py:155–172` → `chaosgen/ml/adaptive_selection.py:44–122` → `chaosgen/ml/lab_candidate_analysis.py:77–163`. Requires owner-managed approved bundles and supported synthetic capture; registry availability was not checked. |
| Wired through backend; live success unknown | Selected/live analysis and optional scenario staging. | `web/src/pages/TelemetryAdvisorPage.tsx:279–368`; `chaosgen/api/routes/telemetry.py:282–340,373–407`; `chaosgen/gui/analysis_pipeline.py:174–298`. Persisted model must load; no model means dynamic fit. This is different from adaptive selection. |
| Wired through backend; execution not exercised | Catalog staging, HITL approval/rejection, direct run and HALT. | `chaosgen/api/routes/catalog.py:58–114`; `chaosgen/api/routes/pending.py:105–180`; `chaosgen/api/routes/experiments.py:44–92`; `chaosgen/api/routes/control.py:29–47`. Frontend callers are listed in section 2. |
| Wired read/display features | Module inventory, history, audit/export, latest operational verdict; settings/probe handlers are called. | `chaosgen/api/routes/modules.py:19–30`; `chaosgen/api/routes/experiments.py:24–33`; `chaosgen/api/routes/audit.py:14–65`; `chaosgen/api/routes/verdict.py:14–43`; section 2 page callers. No saved state or probe target was accessed. |
| Partial presentation | Capture model decision is shown above review, but review/export itself lacks selection metadata. Evaluation does not provide anomaly alignment. | `web/src/components/CaptureAnalyzePanel.tsx:13,57–66`; `web/src/components/TelemetryReviewPanel.tsx:72–80,106–114`; `chaosgen/api/telemetry_review.py:179–206`; `web/src/pages/EvaluationPage.tsx:145–146`. |
| Explicit stub | Settings Notifications and Serverless. Chat has an explicit stub mode, shown in the drawer; this is conditional, not proof the current chat uses a real provider. | `web/src/pages/SettingsPage.tsx:1789–1809`; `chaosgen/api/routes/chat.py:101–107,274–303`; `web/src/components/AIChatDrawer.tsx:94–100`. |
| No confirmed dead frontend code | Graph zero-degree results include live JSX/event handlers. Do not delete those based on graph degree. Backend chat streaming has no frontend caller found in the bounded source search; the drawer calls non-streaming `api.chat`. | `web/src/App.tsx:14–35`; `web/src/components/AIChatDrawer.tsx:43–46`; `web/src/lib/api.ts:277–301`; `chaosgen/api/routes/chat.py:307–308`. This is an unused frontend integration surface, not proof the backend route has no other clients. |

Tests present are evidence of intended cases, not a current pass: capture UI tests mock the API (`web/src/components/CaptureAnalyzePanel.test.tsx:8,25–70`); the older job has a mocked route-remount test (`web/src/pages/TelemetryAdvisorPage.test.tsx:351–389`). The Playwright honesty suite performs API mutations in setup, so it was not run against an unknown target (`web/e2e/honesty.spec.ts:34–56`).

## 4. Inconsistencies

Severity is the survey's judgment of user impact, not a measured incident rate.

| Inconsistency | Pages involved | Evidence | Matters |
|---|---|---|---|
| Two analysis experiences: capture always uses adaptive selection; older Analyze has selected-model/dynamic-fit knobs. No common mode/result view. | Telemetry capture vs older Telemetry flow | `web/src/components/CaptureAnalyzePanel.tsx:20–22,60–62`; `web/src/components/TelemetryAnalysisOptions.tsx:102–115`; `chaosgen/api/routes/telemetry.py:116–117,68`; `web/src/pages/TelemetryAdvisorPage.tsx:326–337`. | **High** — controls beside the capture panel can be mistaken for controls that affect it. |
| Capture result/job is tied to its mounted child; older result/job UI is stored in QueryClient across route changes. | Same two flows | `web/src/components/CaptureAnalyzePanel.tsx:8–14`; `web/src/pages/TelemetryAdvisorPage.tsx:108–127,339–346`. | **High** — returning to Telemetry gives different result continuity. |
| Model decision lives outside the reusable review and its export. Review shows model paths, but not adaptive bundle/reason. | Capture result, review/export | `web/src/components/CaptureAnalyzePanel.tsx:13,60–66`; `web/src/components/TelemetryReviewPanel.tsx:72–80,106–114`; `chaosgen/api/telemetry_review.py:179–206`. | **High** — exported review loses the selection explanation shown on screen. |
| A completed no-scenario analysis is described as “No experiments queued… Check Prom/Loki,” even when scenario generation was deliberately disabled. | Older Telemetry result vs capture result | `web/src/lib/analyzeTelemetryJob.ts:36–47`; `web/src/pages/TelemetryAdvisorPage.tsx:334,342`; `web/src/components/CaptureAnalyzePanel.tsx:59–62`. | **Medium** — success can read like a connection problem. |
| Query failures look like healthy/empty state on several pages, while Evaluation and Modules show errors explicitly. An empty HITL queue even says the orchestrator is IDLE without consulting status. | Dashboard, Catalog, Telemetry, Audit, Experiments vs Evaluation/Modules | `web/src/pages/DashboardPage.tsx:123–149`; `web/src/pages/CatalogPage.tsx:35–40,183–190`; `web/src/pages/TelemetryAdvisorPage.tsx:199–205,759–764`; `web/src/pages/AuditPage.tsx:107–116`; `web/src/pages/EvaluationPage.tsx:56–65`; `web/src/pages/ModulesPage.tsx:38–41`. | **High** — unavailable data can be read as no work/no fault. |
| Refresh invalidates `['audit']`, but Audit observes `['audit-recent']` and `['audit-summary']`; these are different first key values. | HALT/direct run/maintenance/SSE vs Audit | `web/src/pages/DashboardPage.tsx:118`; `web/src/pages/ExperimentsPage.tsx:133,148`; `web/src/pages/SettingsPage.tsx:522`; `web/src/hooks/useEventStream.ts:64`; `web/src/pages/AuditPage.tsx:84–92`. | **Medium** — immediate refresh misses; Audit waits for its five-second polling. |
| “Active” environment means display-only context in Dashboard, persisted execution profile in Telemetry/Experiments, and chat context comes from the display selection. Audit filters by broad environment type. | Dashboard, Telemetry, Experiments, Chat, Audit | `web/src/pages/DashboardPage.tsx:212–216`; `web/src/pages/TelemetryAdvisorPage.tsx:450–458`; `web/src/pages/ExperimentsPage.tsx:87–90`; `web/src/components/AIChatDrawer.tsx:43–46`; `web/src/pages/AuditPage.tsx:16–24,120–125`. | **High** — similarly named selections have different execution effects. |
| Outcome totals use different rules. Dashboard accepts PASS/PASSED/SUCCESS and treats ROLLBACK as failure/HALT; Experiments expects exact PASS/FAIL and HALTED/ABORTED. Audit counts events, including successful operations, rather than runs. | Dashboard, Experiments, Audit | `web/src/pages/DashboardPage.tsx:141–149`; `web/src/pages/ExperimentsPage.tsx:168–183`; `chaosgen/api/routes/audit.py:42–60`. | **High** — totals cannot be compared as resilience results. |
| Audit reimplements verdict/run-ID extraction and prefers history, instead of the shared verdict helpers used by Dashboard/Evaluation. Its fallback checks only top-level run ID. | Audit vs Dashboard/Evaluation | `web/src/pages/AuditPage.tsx:139–165`; `web/src/lib/verdict.ts:33–54`; `web/src/pages/EvaluationPage.tsx:28–30`; `web/src/pages/DashboardPage.tsx:160–163`. | **Medium** — metadata-only run IDs or INCONCLUSIVE semantics can diverge. |
| Sidebar says “Evaluation & Alignment”; page shows an operational verdict and explicitly says AI alignment is not included. | Sidebar vs Evaluation | `web/src/components/Sidebar.tsx:101–105`; `web/src/pages/EvaluationPage.tsx:40–43,145–146`. | **Medium** — navigation promises a feature the destination does not provide. |
| Browser operator is edited in TopBar and Settings with separate local state. Settings also has a server policy operator field. API writes read localStorage at request time. | TopBar, Settings, every mutation | `web/src/components/TopBar.tsx:31–57`; `web/src/pages/SettingsPage.tsx:416,557–559,1083`; `web/src/lib/api.ts:16–22,44–46`. | **Medium** — visible identity can lag the identity sent by another editor. |
| Forms save differently: Settings has explicit Save; its probe first activates/saves the draft; older Analyze persists advanced knobs before analyzing. Capture does neither. | Settings, Telemetry | `web/src/pages/SettingsPage.tsx:501–514,530–554`; `web/src/pages/TelemetryAdvisorPage.tsx:279–319`; `web/src/components/CaptureAnalyzePanel.tsx:12`. | **High** — a check/analyze action can have persistent side effects unlike neighboring controls. |
| Errors, confirmations and buttons are repeated differently: browser alerts, inline banners, a shared ConfirmDialog, Catalog's custom 409 modal, and Telemetry's custom Arm modal. Reject failures lack a visible message. | Catalog, Dashboard, Experiments, Settings, Telemetry | `web/src/pages/CatalogPage.tsx:59–68,292–330`; `web/src/pages/DashboardPage.tsx:109–120`; `web/src/pages/SettingsPage.tsx:525–526`; `web/src/pages/TelemetryAdvisorPage.tsx:238–255,934–1040`. | **Medium** — inconsistent recovery and duplicated confirmation logic. |
| TopBar polls connection checks; Dashboard shows configuration readiness; Telemetry requires a separate local check to unlock Custom. | Shared TopBar, Dashboard, Telemetry | `web/src/components/TopBar.tsx:47–50`; `web/src/pages/DashboardPage.tsx:75–78`; `web/src/pages/TelemetryAdvisorPage.tsx:98,415–439`; `web/src/components/GuidedSignalsPanel.tsx:82,138`. | **Medium** — configured, reachable, and locally checked are three different states. |
| Old E2E navigation still clicks buttons and expects Operations/Observation groups; current navigation uses links and Advise/Run/Review. | Tests vs Sidebar | `web/e2e/hitl-flow.spec.ts:14–15,27,40`; `web/src/components/Sidebar.tsx:39–43,47–53,69–73,90–94`. | **Medium** — these checks cannot support a current end-to-end success claim. |
| Module row status text is always “idle,” even when the status changes its color. | Modules vs operation/status views | `web/src/pages/ModulesPage.tsx:55,67–72`; `web/src/pages/DashboardPage.tsx:329–332`. | **Low** — inventory status is ambiguous; it is not an execution-state display. |

Selected/adaptive visibility by page: **Telemetry** is the only page with analysis controls and actual model execution text; capture adds adaptive bundle/reason. **Settings** exposes LLM provider/model, a different concept from the anomaly model (`web/src/pages/SettingsPage.tsx:1000–1038`). **Dashboard/Evaluation** show operational verdicts, not adaptive decisions (`web/src/pages/DashboardPage.tsx:160–163`; `web/src/pages/EvaluationPage.tsx:28–33`). **Audit** can list selection audit events but its facts panel is run-centric (`chaosgen/api/routes/telemetry.py:365–370`; `web/src/pages/AuditPage.tsx:135–168`). **Catalog/Experiments/Modules** have no selected/adaptive controls in their full page source; their forms and calls are inventoried in section 2. Do not label LLM choice, cluster K, anomaly-model choice and adaptive bundle choice as the same “model.”

## 5. Archify diagrams

All are standalone Archify architecture diagrams: topology is used for routes, containment and request flow. Source references are pinned to `bf4a2f5`; the fourth diagram is explicitly a **proposal**, not existing code.

- [Page and route map](frontend-survey-20261103/01-routes.html)
- [Grouped component tree](frontend-survey-20261103/02-components.html)
- [Page → API → backend](frontend-survey-20261103/03-data-flow.html)
- [Proposed upload → analyze → result + model decision](frontend-survey-20261103/04-proposed-main-flow.html)

Editable JSON specifications and SHA-256 delivery receipts sit beside each HTML. Diagram validation/visual status is recorded in the companion `diagram-checks.md`.

## 6. Smallest cleanup steps, biggest win first

These are proposals only; no cleanup was implemented.

1. Keep capture upload as the main analysis entry. Put live telemetry and execution tools behind clearly named sections. State “Adaptive capture” versus “Selected model / dynamic fit” beside each submit button. Reuse existing panels; avoid a new page framework. Addresses rows 1 and 7.
2. Reuse the existing QueryClient job/result pattern for capture. Give each result its source, mode, bundle, reason and UNKNOWN/coverage evidence, and retain these in the existing review export. Never change a runtime default as a side effect. Addresses rows 2–4.
3. Show loading, failed, empty and stale data separately, starting with Dashboard and the approval queue. Derive IDLE from status, never queue length. Add visible reject errors. Addresses rows 5 and 13.
4. Correct the Audit invalidation keys and reuse verdict/run-ID helpers. Label event totals separately from run outcomes; normalize run outcome counting once for Dashboard and Experiments. Addresses rows 6, 8 and 9.
5. Rename display selection to “View filter” and persisted selection to “Execution profile.” Keep explicit Save/Activate actions and make their effects visible before probes/analysis. Use the same execution-profile context for chat suggestions where execution intent is meant. Addresses rows 7 and 12.
6. Reuse ConfirmDialog and one inline operation-message pattern in the existing pages. Keep staged, approved and direct-execute actions distinct; do not remove readiness or confirmation gates. Share browser operator state between its editors. Addresses rows 11 and 13.
7. Rename Evaluation navigation, label configuration versus live connectivity, correct module status text, and repair stale E2E selectors with isolated synthetic targets before claiming end-to-end completion. Addresses rows 10 and 14–16.

Blast radius of this delivery: documentation and generated diagrams only. No operational resilience claim or chaos hypothesis was executed. Rollback is a documentation-only revert; neither it nor this survey needs a lab restart or touches the 5 November healthy-window scoring.
