# Architectural Plan: Phase 2 Web SPA Parity Blueprint (Feature Branch)

> **BRANCHING & THESIS BOUNDARY (Corrected Framing — do not invent Operator orders):**  
> - **Main / thesis SoR:** PySide6 + Phase 1 API + main-branch E2E remain the **system-of-record for defense**. This plan does **not** override a prior Code Freeze on `main`.  
> - **This plan’s scope:** Parallel work on the **feature branch**. Branch may mutate `web/` and additive API routes; merge to thesis-locked `main` only with an explicit Operator merge decision.  
> - **Why work can proceed on the branch:** Operator clarified that post-defense deferral is **not** required here because `main` already carries the defense E2E path. That is a **branching strategy**, not a forged “Operator Directive: IMMEDIATE EXECUTION” label.  
> - **Hard gate before any Stage coding:** Decisions **G1** and **G2** in §0 must be **LOCKED in writing**. Until then, Stages 1–4 are **design-ready only**.

---

## 0. Execution Gate (BLOCKING — Operator Lock Required)

| # | Decision | Options | Status |
|---|---|---|---|
| **G1** | Frontend strategy | **A** Clean-slate rewrite \| **B** In-place upgrade of existing `web/` (~15 files / ~2.7k LOC) | **LOCKED = B** (2026-09-13) |
| **G2** | Concurrency ambition this Phase 2 slice | **A** UX + Pending/Exec Queue + `max_concurrent` setting; backend remains serial \| **B** Real multi-infra concurrent workers now \| **C** Serial FIFO only | **LOCKED = A** (2026-09-13) |

**Locks recorded:** G1=**B**, G2=**A**.  
**Authorization slice:** **Stage 1 only.** After Stage 1 completes, STOP for Operator review + raw evidence before Stage 2a.  
**Rule:** No mid-stage creep from G2=A into G2=B. Do not start Stage 2a/2b/3/4 until Operator re-authorizes.

**Schema honesty:** Cursor `.plan.md` todos support only `id` / `content` / `status` — **no `depends_on`**. Gate enforcement is **manual discipline** (`[WAIT GATE]` in content + Operator refusal if a stage flips to `in_progress` early). See Cursor plan §0a.

**Route inventory evidence:** [`architecture/phase2/route-inventory-evidence.md`](architecture/phase2/route-inventory-evidence.md) — **22 canonical + 1 alias** (retracts “19 routes”).

---

## 1. Goals, Non-Goals, and Academic Integrity

### Core Goals
1. Establish functional parity between the self-hosted Web SPA and the desktop PySide6 GUI **on the feature branch**.
2. Directly consume the FastAPI sidecar routes documented in [`architecture/phase2/route-inventory-evidence.md`](architecture/phase2/route-inventory-evidence.md) (**22 canonical** HTTP bindings + **1** hidden orphan-sweep alias; prior “19 routes” claim retracted).
3. Leverage proven industrial SRE interface patterns (inspired by architectural principles in Versus Incident): layered application shell, resilient client data fetching with pause-on-blur, truth-table status indicators, and contextual detail drawers.
4. Maintain strict enterprise honesty guarantees: zero false alarms, transparent 409 Conflict toasts, and explicit 422 Blast Radius policy rejection banners.

### Non-Goals (Scope Boundary)
- **Do not break PySide6 or existing tests on the integration path:** Keep the pytest suite green on this branch; never force-merge broken state to thesis `main`.
- **No complex enterprise identity infrastructure:** No SSO, SAML, OAuth2, or multi-tenant RBAC in this phase.
- **No backend restructuring for UI convenience:** Frontend adapts to existing backend domain models (additive routes such as chat are allowed when gated).
- **No silent scope creep** from concurrency option A into B without a new Operator lock.

### Academic Integrity & Self-Authorship Directive
- **Principle:** Architectural paradigms (Information Architecture, UX flows, FSM status truth tables) are referenced as design inspiration only.
- **Rule:** **Zero copy-pasting or line-by-line porting** of external source code. All React/TypeScript components, state management hooks, and event consumers must be designed and authored natively for ChaosGen's finite state machine (FSM) semantics and chaos verification workflows.

---

## 2. Strategic Evaluation: In-Place Upgrade of `web/` vs. Clean-Slate Rewrite

The question of whether to reuse the existing `web/` prototype or author a clean-slate frontend is architectural fork **G1** (see §0):

| Evaluation Criteria | Option A: Clean-Slate Rewrite | Option B: In-Place Upgrade of `web/` (Recommended) |
| :--- | :--- | :--- |
| **Current Inventory** | 0 files. Full rebuild. | **15 files, 2,746 LOC, 20 API methods** already scaffolded and passing Playwright E2E happy-path. |
| **Speed & Velocity** | Slow. Requires re-scaffolding Vite, Tailwind, routing, type definitions, and layout components. | **High.** Preserves existing layout, design tokens, and domain schemas; isolates effort to data-fetching hardening. |
| **Regression Risk** | High. High likelihood of misaligning schemas with FastAPI's 19 existing routes. | **Low.** Existing API client (`web/src/lib/api.ts`) already maps 1-to-1 to backend routes. |
| **Academic Attribution** | Clean slate eliminates any ambiguity regarding prototype vs final thesis deliverable. | Requires explicit documentation in thesis that Phase 2A prototype was authored in exploratory phase and hardened in Phase 2. |

> **G1 status:** UNLOCKED. Recommendation = **B**. Stages must not assume B until Operator locks it.

---

## 2b. Concurrency Gate (G2)

See §0 and [`architecture/phase2/feature-workspace-brainstorm.md`](architecture/phase2/feature-workspace-brainstorm.md). Recommended **A** (UX + queues; serial backend). Status UNLOCKED.

## 3. Deployment Topology & Minimal Security Gate

### 3.1 Production vs. Development Deployment Topology
- **Production (Self-Hosted Single-Port):**
  - Web SPA is compiled into static distribution assets (`web/dist`).
  - FastAPI sidecar serves the SPA statically at `/` via `StaticFiles` (already implemented in `chaosgen/api/app.py`).
  - The entire application runs on a single port (`http://127.0.0.1:8765`), eliminating CORS complexity and multi-port orchestration.
- **Local Development:**
  - Vite dev server runs at `http://localhost:5173`, proxying `/v1/*` and `/health` requests to FastAPI at `127.0.0.1:8765`.

### 3.2 Lightweight Security Gate (Gateway Secret & Operator Identity)
To prevent unauthorized users on the local network from triggering destructive chaos injections:
- **Mandatory Operator Identity:** Header `X-Operator-Name` remains required on all mutating endpoints (`POST`, `PUT`, `DELETE`).
- **Optional Gateway Secret:** Support `X-Gateway-Secret` header, validated against `CHAOSGEN_GATEWAY_SECRET` (configured via environment or settings).
- **Web UI Handling:** The Web console prompts the operator for the Gateway Secret once and stores it in `sessionStorage`. Mutating requests attach this secret automatically.

### 3.3 Explicit Audit Semantics for Emergency Actions
- For emergency stops via `POST /v1/halt`, the backend audit logger will record `path_used="api_halt"` (differentiated from `api_hitl`), ensuring unambiguous attribution in the audit trail.

### 3.4 Route Normalization & Alias Cleanup (`POST /v1/orphan-sweep`)
- **Root Cause Analysis (Git Verified @ `b903ac1`):** In commit `b903ac1`, both `@router.post("/orphan-sweep")` (canonical OpenAPI schema route) and `@router.post("/control/orphan-sweep", include_in_schema=False)` (backward-compatible alias) were introduced simultaneously. The alias was retained to avoid breaking early test assertions in `tests/test_api_sidecar.py` (lines 86, 439) and the initial prototype call in `web/src/lib/api.ts` (line 106).
- **Feature-branch normalization (only after §0 G1/G2 lock):**
  1. Standardize `web/src/lib/api.ts` to call canonical `POST /v1/orphan-sweep`.
  2. Update `tests/test_api_sidecar.py` to assert canonical `POST /v1/orphan-sweep`.
  3. Remove the hidden alias `@router.post("/control/orphan-sweep")` **on this branch**; merge to `main` only when Operator accepts the PR.
  4. This is branch-local OpenAPI hygiene — not a claim that a prior “post-defense freeze on main” was cancelled.

---

## 4. Multi-Disciplinary Domain Mapping & Web Integrations

ChaosGen is fundamentally a hybrid platform at the convergence of **DevOps, Chaos Engineering, AIOps, and SRE**. The Web SPA reflects these four distinct yet interconnected domains:

```mermaid
graph TD
    subgraph AIOps [1. AIOps Domain]
        AIOps_Telem[Live/Export Telemetry Ingest]
        AIOps_ML[Unsupervised ML Anomaly Clustering]
        AIOps_Gate[Incident Gatekeeper Blip Filter]
        AIOps_LLM[LLM Advisor Hypothesis Generator]
    end

    subgraph ChaosEng [2. Chaos Engineering Domain]
        Chaos_Catalog[Multi-Arch Scenario Catalog]
        Chaos_Hatch[Direct Operator Injection Hatch]
        Chaos_Blast[Pre-Run Blast Radius Guard 422]
        Chaos_Halt[Emergency Instant HALT Button]
        Chaos_Sweep[Orphan Resource Sweeper]
    end

    subgraph SRE [3. SRE & Resilience Domain]
        SRE_Honesty[Truth-Table Status Honesty Pill]
        SRE_HITL[5-Column HITL Staged Approval Gate]
        SRE_Verdict[Expectation Verdict & SLI Alignment]
        SRE_Audit[Immutable JSONL Audit Timeline]
        SRE_Run[Run Resolver Terminal State Ledger]
    end

    subgraph DevOps [4. DevOps & Infrastructure Domain]
        DevOps_Sidecar[Single-Port Self-Hosted Sidecar 8765]
        DevOps_SSE[Real-Time SSE Event Log Drawer]
        DevOps_Config[Zero-Restart Hot-Reload Settings]
        DevOps_Auth[Operator Identity & Gateway Secret Gate]
    end

    AIOps -->|Synthesizes Fault Hypothesis| SRE_HITL
    Chaos_Catalog -->|Queues Staged Scenario| SRE_HITL
    SRE_HITL -->|Operator Authorizes| Chaos_Hatch
    Chaos_Hatch -->|Trigger Injection & Rollback| SRE_Verdict
    DevOps_SSE -.->|Streams State & Heartbeat| SRE_Honesty
    Chaos_Halt -.->|Forces Immediate Rollback| SRE_Audit
```

### Detailed Breakdown of Integrated Web Capabilities by Domain & Implementation Reality:

To prevent scope creep, every capability is audited against current source code (`web/src/` and `chaosgen/api/routes/`):

| Domain | Capability / Feature | Associated Route | Implementation Status in `web/` (Audited) |
| :--- | :--- | :--- | :--- |
| **AIOps** | **Telemetry Health & Connectivity** | `GET /v1/telemetry/ready`<br/>`POST /v1/telemetry/check` | **[IMPLEMENTED]** In `TopBar.tsx` and `TelemetryAdvisorPage.tsx`. Supports live endpoint testing. |
| **AIOps** | **Telemetry Ingestion & Lookback** | `POST /v1/telemetry/analyze` | **[IMPLEMENTED]** In `TelemetryAdvisorPage.tsx`. Supports lookback input (1-168h) and live/export toggle. |
| **AIOps** | **ML Clustering Algorithm Selector** | `POST /v1/telemetry/analyze` (`clustering_mode`, `n_clusters`) | **[BACKEND READY / UI OUT OF SCOPE]** Backend supports it; frontend defaults to auto. Excluded from parity scope. |
| **AIOps** | **Incident Gatekeeper Blip Filter** | `POST /v1/telemetry/analyze` (`skip_gatekeeper`) | **[BACKEND READY / UI OUT OF SCOPE]** Backend supports it; frontend defaults to enabled. Excluded from parity scope. |
| **AIOps** | **LLM Scenario Generator** | `POST /v1/telemetry/analyze` (`llm_provider`) | **[IMPLEMENTED]** In `TelemetryAdvisorPage.tsx` with Ollama and OpenAI selectors. (Other providers are future backlog). |
| **AIOps / Copilot** | **Conversational Generative AI Chat Assistant** | `POST /v1/chat`<br/>`POST /v1/chat/stream` | **[NEW - CORE IDENTITY]** Interactive Generative Chat Copilot for Chaos Engineering. Context-aware prompt-to-UCAL generation, hypothesis explanation, and Action Cards. Strictly zero autonomous execution. |
| **AIOps** | **Service Discovery Topology Map** | `GET /v1/discovery/map` | **[FUTURE PROPOSAL / OUT OF SCOPE]** Neither backend route nor UI component exists. Strictly future backlog. |
| **Chaos Eng** | **Scenario Catalog & Queue Dispatch** | `GET /v1/catalog`<br/>`POST /v1/catalog/{name}/queue` | **[IMPLEMENTED]** In `CatalogPage.tsx`. Supports card browsing, target overrides, and amber 409 conflict modal. |
| **Chaos Eng** | **Direct Injection Hatch** | `POST /v1/experiments/run` | **[IMPLEMENTED]** In `ExperimentsPage.tsx`. Operator can input raw JSON fault payload to inject directly. |
| **Chaos Eng** | **Blast Radius Guard** | Intercepts `422 Unprocessable Entity` | **[IMPLEMENTED]** In `ExperimentsPage.tsx` and `TelemetryAdvisorPage.tsx`. Displays error banner on policy rejection. |
| **Chaos Eng** | **Emergency Instant HALT** | `POST /v1/halt` | **[IMPLEMENTED]** In `ExperimentsPage.tsx` and `TopBar.tsx`. Red button immediately halts execution and rolls back. |
| **Chaos Eng** | **Orphan Resource Sweeper** | `POST /v1/control/orphan-sweep` | **[IMPLEMENTED]** In `SettingsPage.tsx`. Button sweeps lingering test pods/iptables rules. |
| **SRE** | **Honesty Truth-Table Pill** | `GET /v1/status`, `GET /health` | **[IMPLEMENTED]** In `TopBar.tsx`. Honest multi-state indicator (`idle`, `pending_approval`, `injecting`, `verifying`, `rollback`). |
| **SRE** | **5-Column HITL Approval Table** | `GET /v1/pending`<br/>`POST /v1/pending/{id}/approve`<br/>`POST /v1/pending/{id}/reject` | **[IMPLEMENTED]** In `TelemetryAdvisorPage.tsx`. Includes 2-step confirmation modal ("Arm Injection"). |
| **SRE** | **Verdict Alignment Console** | `GET /v1/verdict/last` | **[IMPLEMENTED]** In `EvaluationPage.tsx`. Fetches and displays latest CTK alignment report and raw manifest. |
| **SRE** | **Immutable Audit Incident Timeline** | `GET /v1/audit/summary`<br/>`GET /v1/audit/recent` | **[IMPLEMENTED]** In `AuditPage.tsx`. Filter tabs (`all`, `hitl`, `direct`, `safe`, `aborted`) with narrative vs facts modal. |
| **SRE** | **Run History Resolver** | `GET /v1/experiments/history` | **[IMPLEMENTED]** In `ExperimentsPage.tsx`. Resolves unified terminal run outcomes (`PASS`, `FAIL`, `PARTIAL`, `HALTED`). |
| **DevOps** | **Single-Port Self-Hosted Sidecar** | Mounts `web/dist` at `/` | **[IMPLEMENTED]** In `chaosgen/api/app.py`. FastAPI serves static assets and SPA index on port 8765. |
| **DevOps** | **Real-Time SSE Event Log Drawer** | `GET /v1/events/stream` | **[IMPLEMENTED]** In `EventDrawer.tsx` via `useEventStream.ts`. Slide-over drawer streaming FSM events. |
| **DevOps** | **Zero-Restart Hot-Reload Settings** | `GET /v1/settings`<br/>`PUT /v1/settings` | **[IMPLEMENTED]** In `SettingsPage.tsx`. Form modifies endpoints and identity with masked secrets. |
| **DevOps** | **Operator Identity & Gateway Secret** | Headers: `X-Operator-Name`, `X-Gateway-Secret` | **[IMPLEMENTED]** In `web/src/lib/api.ts`. Attaches operator header; gateway secret prompt added in Phase 2 Stage 2. |

---

## 5. Feature Parity Matrix & Route Inventory

Each endpoint is explicitly classified as **`[EXISTING]`** (verified in Phase 1) or **`[NEW - Backend Needed in Phase 2]`**:

### 5.1 Dashboard & Cluster Health (Priority: P0)
- **PySide6 Equivalent:** Prometheus/Loki connectivity indicators, system overview, target cluster status.
- **Web SPA Deliverable:** `TelemetryAdvisorPage` with TopBar Honesty Pill reflecting live FSM states (`idle`, `pending_approval`, `injecting`, `verifying`, `rollback`).
- **API Inventory:**
  - `GET /health` **`[EXISTING]`** - Sidecar process liveness probe.
  - `GET /v1/status` **`[EXISTING]`** - Active FSM state, active run metadata, pending approval count.
  - `GET /v1/telemetry/ready` **`[EXISTING]`** - Verification of configured Prometheus/Loki endpoints.
  - `POST /v1/telemetry/check` **`[EXISTING]`** - Active live ping probe to Prometheus and Loki instances.
  - `GET /v1/discovery/map` **`[FUTURE PROPOSAL / OUT OF SCOPE]`** - Dynamic node-edge service topology. **Not in current Phase 2 stages (including Stage 2c Dashboard).** Corrected 2026-09-13: previously mislabeled “NEW - Backend Needed in Phase 2” in this section; capability matrix row already said OUT OF SCOPE — that label wins.

> **Stage 2c (design):** Dedicated `DashboardPage` at `/` expands overview beyond Honesty Pill alone — see [`architecture/phase2/stage2c-dashboard-overview.md`](phase2/stage2c-dashboard-overview.md). Honesty Pill remains global chrome. Implementation WAIT GATE.
### 5.2 Experiment Control & HITL Approval Gate (Priority: P0)
- **PySide6 Equivalent:** `AdvisorView` (Step 3 Review Results) and `ExperimentsView` (Active execution console with emergency HALT).
- **Web SPA Deliverable:** 5-column HITL approval table, two-step "Arm Injection" modal, immediate emergency HALT button, real-time stage progress bar.
- **API Inventory:**
  - `GET /v1/pending` **`[EXISTING]`** - Queue of AI-recommended scenarios awaiting operator verdict.
  - `POST /v1/pending/{index}/approve` **`[EXISTING]`** - Operator approval and execution trigger.
  - `POST /v1/pending/{index}/reject` **`[EXISTING]`** - Rejection of a single scenario.
  - `POST /v1/pending/reject-all` **`[EXISTING]`** - Draining of entire pending queue.
  - `POST /v1/halt` **`[EXISTING]`** - Immediate abort of active experiment (assigns `path_used="api_halt"`).
  - `POST /v1/experiments/run` **`[EXISTING]`** - Direct operator execution hatch with blast radius pre-validation.

### 5.3 Incident Audit Trail & History (Priority: P1)
- **PySide6 Equivalent:** Audit history table, event filtering, raw JSON inspection modal.
- **Web SPA Deliverable:** Incident timeline with counted filter badges, right-side `PeekPanel` drawer for narrative vs. raw telemetry inspection without leaving the view.
- **API Inventory:**
  - `GET /v1/audit/summary` **`[EXISTING]`** - Aggregate counts by category (`all`, `hitl`, `direct`, `safe`, `aborted`).
  - `GET /v1/audit/recent` **`[EXISTING]`** - Append-only JSONL audit events.
  - `GET /v1/experiments/history` **`[EXISTING]`** - Resolved run history with terminal states (`PASS`, `FAIL`, `PARTIAL`, `HALTED`), resolving the orphan `[STARTED]` status.
  - `POST /v1/control/orphan-sweep` **`[EXISTING]`** - Automated cleanup of leaked chaos resources.

### 5.4 System Configuration & Settings (Priority: P1)
- **PySide6 Equivalent:** `SettingsView` with endpoint configuration, LLM provider selection, credential masking, immediate hot-reload.
- **Web SPA Deliverable:** `SettingsPage` with categorized sub-panels (Telemetry Endpoints, LLM Providers, Chaos Invariant Policies), masked secrets, and 409 mutation lock during active experiments.
- **API Inventory:**
  - `GET /v1/settings` **`[EXISTING]`** - Current system configuration with masked secrets.
  - `PUT /v1/settings` **`[EXISTING]`** - Atomic settings update (returns 409 Conflict if experiment is running).

### 5.5 Scenario Catalog & Promotion (Priority: P2)
- **PySide6 Equivalent:** `CatalogView` with builtin/promoted template selection, HITL queue dispatch.
- **Web SPA Deliverable:** Grid catalog view with fault category filtering, amber 409 modal for queue conflict resolution (`?force=true`).
- **API Inventory:**
  - `GET /v1/catalog` **`[EXISTING]`** - Full catalog of builtin and promoted scenarios.
  - `POST /v1/catalog/{name}/queue` **`[EXISTING]`** - Enqueue scenario into HITL review (409 guard if item exists).
  - `POST /v1/catalog/{name}/promote` **`[NEW - Future Backlog]`** - Dynamic in-app promotion of verified scenarios (CLI/orchestrator promoter exists in backend domain, but HTTP route is not yet exposed).

### 5.6 Realtime Event Streaming (Priority: P1)
- **PySide6 Equivalent:** Native Qt signals and slots across UI threads.
- **Web SPA Deliverable:** Server-Sent Events (SSE) consumer updating TopBar, active execution console, and slide-over event log.
- **API Inventory:**
  - `GET /v1/events/stream` **`[EXISTING]`** - Real-time SSE stream transmitting FSM state transitions, execution progress, and heartbeat pings.

### 5.7 Conversational Generative AI Chat Assistant (Core Identity: Priority P0)
- **Thesis Identity Justification:** For a thesis titled *"An AI Assistant for Chaos Engineering"*, conversational chat is the primary human-AI interface. It transforms batch backend inference into an interactive cognitive partnership.
- **Scope Boundary (Strictly No Autonomous Agent Harness):**
  - **Included:** Conversational chat copilot with streaming tokens, context-aware prompt-to-UCAL scenario authoring, fault hypothesis explanation, post-mortem failure analysis, and interactive Action Cards.
  - **Excluded / Future Backlog:** Autonomous multi-agent loops, autonomous tool-use without human confirmation (agent harness).
  - **SRE Safety Invariant (Zero Direct Execution from Chat):** The Chat Assistant is strictly advisory (`Read-Only / Suggestion-Only`). It CANNOT directly invoke execution APIs or inject chaos into infrastructure. Every scenario generated in chat must be rendered as an Action Card with `[Queue to HITL]` or `[Open in Workbench]`, requiring explicit human authorization through the HITL gate.
- **Web SPA Deliverable:** `AIChatDrawer.tsx` / `ChatCopilotView.tsx` integrated in `AppShell` (toggleable from TopBar or floating button). Supports streaming markdown, syntax-highlighted UCAL YAML snippets, quick prompt chips, and actionable review cards.
- **API Inventory:**
  - `POST /v1/chat` **`[NEW - Core Identity]`** - Standard chat completion accepting message history and system context.
  - `POST /v1/chat/stream` **`[NEW - Core Identity]`** - Real-time token streaming via SSE for conversational latency reduction.

---

## 6. Multi-Infrastructure Control Plane & 4-Pillar Dashboard Architecture

### 6.1 Four Functional Pillars of the Control Cockpit

```mermaid
graph TD
    subgraph DashboardCockpit [Unified Control Plane - AppShell]
        TopBarModule["TopBar (Global Truth-Table & Safety Interlocks)"]
        ContextSwitcher["Multi-Infra Context Switcher (Federation Rail)"]
        
        subgraph CoreWorkspaces [Specialized Domain Workspaces]
            ChaosWorkbench["Pillar 1: Chaos Generator & UCAL Workbench"]
            SRECockpit["Pillar 2: SRE Observability & Kill-Switch Cockpit"]
            AIOpsBrain["Pillar 3: AIOps Discovery & Anomaly Engine"]
            DevOpsPipeline["Pillar 4: DevOps GitOps & Compliance Audit"]
        end
    end

    subgraph AbstractionGateway [FastAPI Core Control Plane]
        AuthRBAC["RBAC & Gateway Secret Guard"]
        DriverLayer["Driver Abstraction Layer (K8s, Docker, Cloud, BareMetal)"]
        TelemetryNormalizer["OTel / Prometheus Semantic Normalizer"]
    end

    DashboardCockpit --> AuthRBAC
    AuthRBAC --> DriverLayer
    AuthRBAC --> TelemetryNormalizer
```

- **Pillar 1: Chaos Engine & Generator (The Core Fault Engine):**
  - **Visual UCAL Workbench:** Schema-driven visual editor for Universal Chaos Abstraction Layer (UCAL) specifications, supporting bi-directional conversion between UI controls and YAML/JSON.
  - **LLM Synthesis vs. AST Validation Pane:** Side-by-side split view comparing LLM hypothesis/reasoning against deterministic AST validation results (target schema, target existence, destructive thresholds).
  - **Blast Radius Heatmap:** Pre-execution blast radius simulation rendering affected blast zones before firing. Automatically blocks injection with HTTP 422 if blast radius limits are exceeded.

- **Pillar 2: SRE & Resilience Cockpit (The Safety Net):**
  - **Global Truth-Table Indicators:** Real-time visual status indicators representing Orchestrator FSM state, driver heartbeat latency, and telemetry pipeline health.
  - **Golden Signals Correlation with Injection Markers:** Time-series charts (Latency, Traffic, Errors, Saturation) overlaid with discrete fault injection timestamps to correlate chaos with system degradation.
  - **Hierarchical Kill-Switch (Emergency HALT):** Two-tier emergency abort: Global HALT (aborts all active runs across all infrastructures) and Target-Scoped HALT (aborts experiments on a specific cluster/host), targeting full rollback in under 60 seconds.
  - **Orphan Resource Sweeper:** Visual inventory and remediation trigger for dangling resources (stale sidecars, abandoned netem rules, leaked test pods).

- **Pillar 3: AIOps & Telemetry Intelligence (The Cognitive Layer):**
  - **Dynamic Dependency Topology Map:** Real-time graph showing service connections and cascading failure paths during active chaos injection.
  - **Anomaly Source Attribution:** Machine learning classification (Isolation Forest / clustering) distinguishing between chaos-induced anomalies and organic background incidents.
  - **HITL Approval Console:** 5-column approval table with risk assessment badges, blast radius analysis, and two-step confirmation dialogs.

- **Pillar 4: DevOps & GitOps Automation (Continuous Resilience):**
  - **CI/CD Chaos Gating:** Resilience score badges and regression gates for automated pipeline decisions.
  - **Immutable Audit Trail:** Append-only timeline displaying operator identity, target infrastructure, execution parameters, dispatch method (`cli` vs `web_spa`), and rollback verification.

---

### 6.2 Multi-Infrastructure Concurrency Management

When concurrently orchestrating chaos across heterogeneous infrastructures (Kubernetes, Docker Compose, Cloud VMs/FaaS, Bare-metal), the dashboard enforces four architectural invariants:

1. **Federated Infrastructure Context Switcher (TopBar Rail):**
   - The TopBar provides a persistent Context Selector:
     - `All Infrastructures` (Aggregated global health and multi-target blast radius view).
     - `k8s://<cluster>/<namespace>` (Scoped to Kubernetes kubeconfig context).
     - `docker://<host-socket>` (Scoped to Docker engine endpoint / Pumba runner).
     - `cloud://<provider>/<region>` (Scoped to Cloud IAM / Lambda / VM runners).
   - Context changes preserve active experiment streams without resetting unrelated telemetry buffers.

2. **Cross-Infrastructure Blast Radius & Failure Domain Isolation:**
   - Multi-target dependency mapping prevents cross-boundary cascading failures (e.g., injecting into a staging container that shares a database with a production Kubernetes cluster).
   - Strict environment tagging (`PROD` red / `STAGING` yellow / `DEV` green) with double-secret verification for production targets.

3. **Telemetry Normalization via OpenTelemetry Semantic Conventions:**
   - Diverse metric sources (Prometheus CRD, Docker Stats / cAdvisor, CloudWatch, Node Exporter) are normalized into standard OpenTelemetry resource attributes (`service.name`, `k8s.cluster.name`, `host.id`, `cloud.provider`).
   - The UI consumes a single normalized telemetry schema regardless of underlying infrastructure.

4. **Fault-Tolerant Independent Execution & Target-Scoped Rollback:**
   - Failure or network partition of one infrastructure driver (e.g., Kubernetes API server timeout) enters a localized `DEGRADED` state and does not stall active experiments or telemetry on Docker or Cloud targets.
   - The Emergency HALT subsystem allows granular target-scoped rollbacks alongside global abort.

---

### 6.3 Dual-Side Architectural Evaluation: Centralized vs. Federated Control Plane

- **Centralized Control Plane (Selected Hub-and-Spoke Pattern):**
  - **Pros:** Single pane of glass for all SRE/Chaos operations; unified AIOps cross-infrastructure correlation; centralized immutable audit logging and compliance reporting.
  - **Cons:** Central control plane represents a critical dependency; requires secure connectivity (SSH Bastion, mTLS, or local agent) to remote infrastructures.
  - **Mitigation:** Backend drivers operate autonomous local failsafe timers; if communication with the central SPA is severed during an active fault, local drivers automatically initiate rollback after the timeout threshold.

- **Federated Independent Micro-Dashboards:**
  - **Pros:** Complete network isolation per infrastructure; zero cross-cluster blast radius.
  - **Cons:** Fragmented operator visibility; impossible to detect multi-tier cascading failures; high operational overhead maintaining multiple frontend instances.
  - **Verdict:** Hub-and-Spoke model provides optimal enterprise operational balance: unified frontend dashboard with decoupled, autonomous backend execution drivers.

---

## 7. Architectural Topology

```mermaid
graph TD
    subgraph BrowserClient [Operator Browser Session]
        AppShellComponent["AppShell & QueryErrorBoundary"]
        TopBarComponent["TopBar (Truth-Table Status, Context Switcher & Auth)"]
        SidebarComponent["Sidebar (Collapsible Navigation Rail)"]
        MainContent["Main Workspace (Dynamic Page Outlet)"]
        PeekPanelComponent["PeekPanel (Contextual Detail Drawer)"]
        EventDrawerComponent["EventDrawer (Live Event Stream)"]
        ChatDrawerComponent["AIChatDrawer (Conversational Copilot Drawer)"]
    end

    subgraph StateEngine [Client Data & State Layer]
        ReactQueryClient["TanStack React Query Cache (Stale-Time & Tab Inactivity Throttling)"]
        SSEClient["Bounded SSE Consumer (Size, Buffer & Timeout Guardrails)"]
        AuthStorage["SessionStorage (Operator Name & Gateway Secret)"]
        ContextState["Context State (Active Infrastructure Filter)"]
        ChatState["Chat History & Streaming State"]
    end

    subgraph APISidecar [FastAPI Sidecar (Port 8765)]
        StaticServer["StaticFiles Mount (/ serving web/dist)"]
        AuthMiddleware["Operator Identity & Gateway Secret Gate"]
        APIRoutes["15+ REST Routes (/v1/*)"]
        EventStreamRoute["SSE Route (/v1/events/stream)"]
        ChatRoute["Chat Routes (/v1/chat & /v1/chat/stream)"]
    end

    subgraph CoreBackend [Core Engine & Multi-Target Drivers]
        Orchestrator["ChaosOrchestrator (FSM Central Engine)"]
        RunResolver["Run Resolver (Terminal State Aggregator)"]
        AuditStore["Audit Store (Append-Only JSONL)"]
        LLMAdvisorEngine["LLM Advisor Engine (Ollama / OpenAI / Anthropic)"]
        K8sDriver["Kubernetes Driver (kubeconfig / SSH Bastion)"]
        DockerDriver["Docker Driver (Engine / Pumba)"]
        CloudDriver["Cloud Driver (IMDS / FaaS / AWS SSM)"]
    end

    AppShellComponent --> TopBarComponent
    AppShellComponent --> SidebarComponent
    AppShellComponent --> MainContent
    MainContent -.-> PeekPanelComponent
    AppShellComponent --> EventDrawerComponent
    AppShellComponent --> ChatDrawerComponent

    MainContent --> ReactQueryClient
    EventDrawerComponent --> SSEClient
    ChatDrawerComponent --> ChatState
    MainContent --> AuthStorage
    TopBarComponent --> ContextState

    ReactQueryClient --> StaticServer
    ReactQueryClient --> APIRoutes
    SSEClient --> EventStreamRoute
    ChatState --> ChatRoute
    AuthStorage -.->|Headers: X-Operator-Name & X-Gateway-Secret| AuthMiddleware
    AuthMiddleware --> APIRoutes
    AuthMiddleware --> ChatRoute

    APIRoutes --> Orchestrator
    APIRoutes --> RunResolver
    APIRoutes --> AuditStore
    ChatRoute --> LLMAdvisorEngine
    ChatRoute -.->|Read-Only Context| Orchestrator
    Orchestrator --> K8sDriver
    Orchestrator --> DockerDriver
    Orchestrator --> CloudDriver
```

---

## 8. Workspace Feature Brainstorm (Web vs GUI + Product Gaps)

Detailed inventory and product brainstorm (pending vs execution queue, catalog CRUD, multi-infra concurrency, audit vs history, evaluation for non-tech operators, Live Event Stream value) lives in:

- **[Feature Workspace Brainstorm](architecture/phase2/feature-workspace-brainstorm.md)**

Key decisions captured there:
- **Pending Approvals (HITL)** and **Execution Queue (Scheduler)** are both required, with distinct UX and APIs.
- Experiments Console must grow from JSON hatch → structured multi-fault / multi-target designer with progress + concurrency model (`max_concurrent_experiments`).
- Audit Trail is **compliance event log**, not Experiments History; Evaluation is the **report** surface for non-tech operators.
- Live Event Stream remains valuable as flight recorder / multi-run heartbeat once concurrency exists.

---

## 9. Modular Implementation Roadmap (Authorized Only After §0 Gate)

Stages below are **design-complete**. They are **not** authorized for coding until G1 and G2 are LOCKED.

**Workload honesty (Claude review accepted):** Former monolithic Stage 2 is **split**:
- **Stage 2a** — HITL + Gateway Secret + ConfirmDialog + `api_halt` (parity hardening)
- **Stage 2b** — Chat Copilot (`/v1/chat`, Action Cards) as a **separate authorized slice**
- **Stage 2c** — Dashboard Overview Tab at `/` (design-only until authorize) — between 2b and Stage 3

Operator may authorize Stage 1 alone, then 2a, then 2b, then 2c later.

To ensure zero guesswork and deterministic engineering, the detailed implementation specifications have been fragmented into modular sub-plans:

- **[Stage 1: Core Client Infrastructure, AppShell & Multi-Infra Rail](architecture/phase2/stage1-infra-appshell.md) (P0 — after gate):**
  - Standardize web client call to canonical `POST /v1/orphan-sweep` and deprecate hidden alias.
  - Install `@tanstack/react-query` and `react-router-dom` in `web/package.json`.
  - Restructure entry point into `AppShell` with `QueryErrorBoundary` keyed by route path.
  - Implement TopBar Infrastructure Context Switcher (`All`, `Kubernetes`, `Docker Compose`, `Cloud`).
  - Implement native bounded SSE consumer (`BoundedSSEClient`) with byte/line ceilings and jittered backoff.
  - **Honesty Pill (FSM / LAST / PROM / LOKI)** in `TopBar.tsx` — delivered with Stage 1 chrome (under-documented in Stage 1 evidence).

- **[Stage 2a: HITL Console & Security Hardening](architecture/phase2/stage2-hitl-ai-copilot.md#stage-2a) (P0 — after gate; Chat excluded):**
  - Convert `TelemetryAdvisorPage` / `ExperimentsPage` to TanStack Query; Gateway Secret; ConfirmDialog; `path_used="api_halt"`; Target-Scoped HALT.

- **[Stage 2b: Conversational AI Chat Copilot](architecture/phase2/stage2-hitl-ai-copilot.md#stage-2b) (P0 — after gate; separate authorization):**
  - Build `POST /v1/chat` and `POST /v1/chat/stream`; `AIChatDrawer.tsx` + `ActionCard.tsx`; Zero Direct Execution invariant.

- **[Stage 2c: Dashboard Overview Tab](architecture/phase2/stage2c-dashboard-overview.md) (P0 — WAIT GATE; design-only):**
  - Dedicated `DashboardPage` at `/`; pending + recent runs + HALT reuse; **no** `GET /v1/discovery/map`.

- **[Stage 2 (legacy monolithic)](architecture/phase2/stage2-hitl-ai-copilot.md) — DEPRECATED as single todo:** content retained in one spec file but plan todos are split 2a/2b/2c.

- **[Stage 3: Contextual PeekPanel & Multi-Domain Audit Console](architecture/phase2/stage3-peekpanel-audit.md) (P1 — after gate):**
  - Replace full-screen audit modals with right-side `PeekPanel` drawer for side-by-side incident analysis.
  - Build `NarrativeVsFactsDiff.tsx` to reconcile LLM reasoning against ground-truth telemetry.
  - Add multi-dimensional filtering by target infrastructure, actor/channel (`cli` vs `web_spa`), and event type in `AuditPage.tsx`.

- **[Stage 4: Browser Honesty Rehearsal Verification](architecture/phase2/stage4-playwright-rehearsal.md) (P1 — after gate):**
  - Execute Playwright E2E suite (`web/e2e/honesty.spec.ts`) verifying the 5 critical edge-case scenarios:
    1. Orchestrator FSM `MachineError` handling.
    2. Concurrent multi-operator approval race resolution (409 Conflict).
    3. Multi-target Blast radius violation handling (422 Unprocessable Entity).
    4. SSE stream partition recovery and auto-reconnect across target context switches.
    5. Mid-session settings persistence without server restart.
