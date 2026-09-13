# Phase 2 Backlog & Architectural Refactoring Blueprint (Post-Thesis)

> **CRITICAL SRE DIRECTIVE (DECISION A+):**  
> **DO NOT EXECUTE MUTATING REFACTORING DURING THESIS WRITING.**  
> - **System of Record for Thesis Defense:** **PySide6 GUI (`chaosgen.gui.main`)** remains the sole verified, authoritative demo interface with 49+ automated checks and rigorous manual HITL rehearsal evidence (`Gate a`, `Gate b`, `Gate c` formally CLOSED and VERIFIED).  
> - **Web SPA (`web/`):** **FROZEN** in current read-mostly prototype state on `feat/api-layer-explore`. No new mutating routes or frontend features are to be added before thesis submission.  
> - **Refactoring Timing:** This document serves as the formal architectural input for Phase 2 Plan Mode post-thesis defense (commencing after November 2026). Do not re-analyze the codebase from zero.

---

## 1. Codebase Inventory (AST Verified: 135 Files, 33,556 LOC)

An automated AST and graph trace (`codebase-memory-mcp`) across `chaosgen/` verified the following exact structural distribution:

| Subsystem / Package | Files | Total LOC | Core Classes & Primary Responsibilities |
| :--- | :---: | :---: | :--- |
| **`chaosgen` (Root)** | 3 | **3,734** | `ChaosOrchestrator` (1,740), `cli.py` (1,986) — Central FSM God-Object & CLI Router |
| **`chaosgen/advisor`** | 12 | **3,267** | `ChaosAdvisor`, `LLMAdvisor`, `ScenarioDescriber`, `ScenarioCatalog`, `CatalogPromoter`, `PromotedStore` |
| **`chaosgen/api` & `routes`** | 15 | **1,042** | FastAPI application factory, lifespan hooks, dependency injection, and 12 REST routes |
| **`chaosgen/bootstrap`** | 4 | **545** | `ObservabilityInstaller` (408), `ConnectionVerifier` (96) — Helm & Stack Provisioning |
| **`chaosgen/config`** | 10 | **1,724** | `ChaosGenSettings` (523), `profile_presets.py` (388), `secrets.py` (241), `connect_routing.py` |
| **`chaosgen/discovery`** | 5 | **1,101** | `ObservabilityProbe` (303), `ArchitectureClassifier` (245), `ServiceMapper` (219), `EnvironmentProbe` |
| **`chaosgen/evaluation`** | 11 | **2,471** | `VerdictAlignment` (547), `ExpectationVerdictEngine` (457), `CtkJournal` (154), `ABComparator` |
| **`chaosgen/gui`** | 7 | **2,314** | `Theme` (647), `AppController` (422), `MainWindow` (373), `AnalysisPipeline` (320), `CtkForm` (366) |
| **`chaosgen/gui/views`** | 9 | **5,500** | `AdvisorView` (1,885), `ExperimentsView` (1,535), `SettingsView` (663), `DiscoveryView` (340) |
| **`chaosgen/gui/widgets`** | 8 | **1,007** | `InteractiveTimelineWidget` (377), `AdvisorPanel` (229), `ExperimentForm` (185) |
| **`chaosgen/ingestion`** | 9 | **1,896** | `ExportLoader` (757), `TelemetryCollector` (282), `LokiClient` (243), `PrometheusClient` (234) |
| **`chaosgen/ml`** | 7 | **2,257** | `AnomalyDetector` (638), `FeatureEngineer` (604), `CanonicalFeatureMapper` (338), `IncidentGatekeeper` (271) |
| **`chaosgen/ml/llm_advisor.py`** | 1 | **258** | **DEAD / ORPHANED CODE** (Verified via graph trace: `callers_total: 0`) |
| **`chaosgen/modules`** | 11 | **2,760** | `NativeK8sBackend` (613), `KubectlChaosModule` (593), `ChaosToolkitModule` (407), `PumbaModule` (391) |
| **`chaosgen/safety`** | 2 | **142** | `BlastRadiusController` (76), `DeadMansSwitch` (66) — Policy & Heartbeat Governance |
| **`chaosgen/schemas`** | 9 | **774** | Domain schemas: `discovery.py`, `scenarios.py`, `faults.py`, `incidents.py`, `telemetry.py` |
| **`chaosgen/storage`** | 6 | **1,587** | `HistoryStore` (855), `AuditStore` (309), `ExclusiveFileLock` (208), `OrphanStore` (67) |
| **`chaosgen/telemetry`** | 3 | **809** | `GuidedCatalog` / `DiscoveredQuery` (508), `PackLoader` (260) |
| **`chaosgen/ucal`** | 3 | **623** | `CtkBuilder` (284), `ChaosTranslator` (254), `SteadyStateValidator` (85) — Hexagonal Intent Translation |
| **`chaosgen/utils`** | 1 | **3** | Package initializer |
| **GRAND TOTAL** | **135** | **33,556** | **15 Class types, 22 Edge types, 3,441 Graph Nodes** |

---

## 2. Architecture Diagrams

### Diagram 1: As-Is Architecture & Dependency Topology (33,556 LOC)

```mermaid
graph TD
    classDef uiLayer fill:#1e293b,stroke:#38bdf8,stroke-width:2px,color:#f8fafc;
    classDef coreLayer fill:#1e1e2e,stroke:#f59e0b,stroke-width:2px,color:#f8fafc;
    classDef aiLayer fill:#1f2937,stroke:#a855f7,stroke-width:2px,color:#f8fafc;
    classDef execLayer fill:#1c1917,stroke:#ef4444,stroke-width:2px,color:#f8fafc;
    classDef deadLayer fill:#450a0a,stroke:#dc2626,stroke-width:2px,stroke-dasharray: 5 5,color:#fca5a5;
    classDef storeLayer fill:#0f172a,stroke:#10b981,stroke-width:2px,color:#f8fafc;

    subgraph PRESENTATION["Presentation & Entry Tiers (9,863 LOC)"]
        CLI["chaosgen/cli.py<br/><b>1,986 LOC</b><br/>31 Click Commands"]:::uiLayer
        GUI["chaosgen/gui/<br/><b>8,821 LOC total</b><br/>• views/ (5,500 LOC)<br/>• widgets/ (1,007 LOC)<br/>• controller & main (795 LOC)"]:::uiLayer
        API["chaosgen/api/ & routes/<br/><b>1,042 LOC total</b><br/>FastAPI Sidecar (12 routes)"]:::uiLayer
    end

    subgraph OBS_INGEST["Telemetry, Discovery & Provisioning (4,351 LOC)"]
        INGEST["chaosgen/ingestion/<br/><b>1,896 LOC</b><br/>Prometheus, Loki, ExportLoader"]:::coreLayer
        DISC["chaosgen/discovery/<br/><b>1,101 LOC</b><br/>ArchClassifier, Probers, ServiceMapper"]:::coreLayer
        TELEM["chaosgen/telemetry/<br/><b>809 LOC</b><br/>GuidedCatalog, PackLoader"]:::coreLayer
        BOOTSTRAP["chaosgen/bootstrap/<br/><b>545 LOC</b><br/>ObservabilityInstaller, ConnectionVerifier"]:::coreLayer
    end

    subgraph INTELLIGENCE["Anomaly Detection & AI Advisor (5,524 LOC)"]
        ML["chaosgen/ml/<br/><b>2,257 LOC</b><br/>AnomalyDetector, FeatureEngineer, Gatekeeper"]:::aiLayer
        DEAD_ML["chaosgen/ml/llm_advisor.py<br/><b>258 LOC</b><br/>[ORPHANED / DEAD CODE]"]:::deadLayer
        ADVISOR["chaosgen/advisor/<br/><b>3,267 LOC</b><br/>LLMAdvisor, Describer, Catalog, Promoter"]:::aiLayer
    end

    subgraph CORE_FSM["Core Orchestration & Governance (1,882 LOC)"]
        ORCH["chaosgen/orchestrator.py<br/><b>1,740 LOC</b><br/>[GOD-OBJECT] Central State Machine (HITL Gate)"]:::coreLayer
        SAFETY["chaosgen/safety/<br/><b>142 LOC</b><br/>BlastRadiusController, DeadMansSwitch"]:::coreLayer
    end

    subgraph EXECUTION["Unified Abstraction & Fault Injection (3,383 LOC)"]
        UCAL["chaosgen/ucal/<br/><b>623 LOC</b><br/>CtkBuilder, Translator, Validator<br/>(Hexagonal Port/Adapter)"]:::execLayer
        MODULES["chaosgen/modules/<br/><b>2,760 LOC</b><br/>k8s_native, kubectl, ctk, pumba, toxiproxy<br/>(Physical Drivers)"]:::execLayer
    end

    subgraph STORAGE["Storage, Audit & History (1,587 LOC)"]
        AUDIT["chaosgen/storage/audit.py<br/><b>309 LOC</b><br/>Append-only Audit Trail"]:::storeLayer
        HIST["chaosgen/storage/history.py<br/><b>855 LOC</b><br/>SQLite Run Ledger"]:::storeLayer
        LOCK["chaosgen/storage/atomic_io.py<br/><b>208 LOC</b><br/>Cross-process File Locking"]:::storeLayer
    end

    subgraph EVAL["Evaluation & Benchmark (2,471 LOC)"]
        EVAL_MOD["chaosgen/evaluation/<br/><b>2,471 LOC</b><br/>VerdictAlignment, ExpectationVerdict, KPI"]:::coreLayer
    end

    K8S[("Kubernetes Multi-Node Cluster / k3s")]
    DOCKER[("Docker / Linux Host")]

    CLI --> ORCH
    GUI --> ORCH
    API --> ORCH

    INGEST --> ML
    TELEM --> DISC
    DISC --> ADVISOR
    BOOTSTRAP -.->|Provision Stack| INGEST

    ML --> ADVISOR
    ADVISOR -->|Synthesized Scenarios| ORCH

    ORCH --> SAFETY
    ORCH -->|Staged Approval| AUDIT
    ORCH --> HIST
    ORCH -->|Approved Actions| UCAL

    UCAL --> MODULES
    MODULES --> K8S
    MODULES --> DOCKER

    ORCH -.->|Run Journal| EVAL_MOD
    EVAL_MOD -.->|Telemetry Verification| INGEST
```

---

### Diagram 2: To-Be Architecture (Domain-Driven, Hexagonal Adapters Intact)

```mermaid
graph TD
    classDef clientLayer fill:#0f172a,stroke:#38bdf8,stroke-width:2px,color:#f8fafc;
    classDef domainLayer fill:#1e1e2e,stroke:#10b981,stroke-width:2px,color:#f8fafc;
    classDef facadeLayer fill:#312e81,stroke:#818cf8,stroke-width:2px,color:#f8fafc;
    classDef infraLayer fill:#18181b,stroke:#71717a,stroke-width:2px,color:#f8fafc;

    subgraph CLIENTS["1. Presentation Layer"]
        GUI_CLIENT["Desktop GUI (PySide6)"]:::clientLayer
        WEB_CLIENT["Web SPA (React + Vite)"]:::clientLayer
        CLI_ROUTER["Modular CLI (click subcommands under cli/commands/)"]:::clientLayer
    end

    subgraph API_GATEWAY["2. Public Facade & API Gateway"]
        FASTAPI["FastAPI Sidecar Router (/v1/*)"]:::facadeLayer
        ORCH_FACADE["OrchestratorFacade<br/>(Slim Public Interface, Lock Delegation)"]:::facadeLayer
    end

    subgraph DOMAINS["3. Consolidated Core Domains"]
        subgraph DOMAIN_OBS["chaosgen/observability/ (~5,000 LOC)"]
            OBS_INGEST["ingest/ (Prometheus, Loki, ExportLoader)"]
            OBS_DISC["discovery/ (Topology, Probing, ServiceMapper)"]
            OBS_PACKS["packs/ (Guided Discovery & Metric Packs)"]
            OBS_PROV["provisioning/ (ObservabilityInstaller, ConnectionVerifier)"]
        end

        subgraph DOMAIN_INTEL["chaosgen/intelligence/ (~5,200 LOC)"]
            INTEL_ML["ml/ (AnomalyDetector, FeatureEngineering)"]
            INTEL_GATE["gatekeeper/ (Transient Blip Filter)"]
            INTEL_LLM["advisor/ (LLMAdvisor, Providers: Ollama/Cloud)"]
            INTEL_CATALOG["catalog/ (ScenarioCatalog, PromotedStore)"]
        end

        subgraph DOMAIN_CORE["chaosgen/engine/ (~2,800 LOC)"]
            CORE_FSM["fsm/ (Execution State Machine)"]
            CORE_SAFETY["safety/ (BlastRadiusController, DeadMansSwitch)"]
            CORE_AUDIT["storage/ (Audit Trail, Run Ledger, File Locks)"]
            CORE_EVAL["evaluation/ (VerdictAlignment, ExpectationEngine)"]
        end

        subgraph DOMAIN_EXEC["chaosgen/execution/ (~3,300 LOC - Hexagonal Architecture)"]
            EXEC_UCAL["translation/ (UCAL Intent Translator & CTK Builder)<br/><b>[PORT / DOMAIN MODEL]</b>"]
            EXEC_DRIVERS["drivers/ (k8s_native, kubectl, pumba, toxiproxy)<br/><b>[INFRASTRUCTURE ADAPTERS]</b>"]
        end
    end

    subgraph INFRA["4. Infrastructure & Runtimes"]
        INFRA_TARGETS["Local k3s / Remote K8s / Docker / Cloud VMs"]:::infraLayer
    end

    GUI_CLIENT --> ORCH_FACADE
    CLI_ROUTER --> ORCH_FACADE
    WEB_CLIENT --> FASTAPI
    FASTAPI --> ORCH_FACADE

    ORCH_FACADE --> CORE_FSM
    ORCH_FACADE --> CORE_SAFETY

    DOMAIN_OBS --> DOMAIN_INTEL
    DOMAIN_INTEL -->|Proposed Scenarios| ORCH_FACADE
    CORE_FSM -->|Approved Actions| EXEC_UCAL
    EXEC_UCAL -->|Resolved Action Plan| EXEC_DRIVERS
    EXEC_DRIVERS --> INFRA_TARGETS
    CORE_FSM --> CORE_AUDIT
    CORE_EVAL -.-> DOMAIN_OBS
```

---

### Diagram 3: Implementation Roadmap & Risk-Calibrated Sequence

```mermaid
timeline
    title Timeline Bảo vệ Hạn Thesis & Kế hoạch Tinh gọn (SRE Discipline)
    section GIAI ĐOẠN 1: KHÓA CHẶT (Tháng 9 - 10/2026)
        Hiện tại (Sep 12) : Phase 1 Merge Gates (a)(b)(c) PASSED : PySide6 GUI là Single System of Record : Đóng băng code mutating
        Tuần 1 - 6 tới : Tập trung 100% thời gian viết Thesis : Thực hiện Rehearsal định kỳ trên local k3s : Ghi nhận ý tưởng vào phase2-backlog.md
    section GIAI ĐOẠN 2: BẢO VỆ THESIS (Tháng 11/2026)
        Bảo vệ Luận văn : Trình diễn live trên PySide6 GUI + local k3s : Zero-downtime SLA đạt chuẩn Enterprise
    section GIAI ĐOẠN 3: PHASE 2 REFACTOR (Post-Thesis)
        Stage 1 (Dead Code) : Prune Dead Code: Xóa chaosgen/ml/llm_advisor.py (258 LOC) : Chạy regression suite
        Stage 2 (Low-Risk Domains) : Hợp nhất chaosgen/observability/ (gồm cả bootstrap/) : Hợp nhất chaosgen/intelligence/ (ml + advisor)
        Stage 3 (Modular CLI) : Tách chaosgen/cli.py (1,986 LOC) thành subcommands độc lập dưới cli/commands/
        Stage 4 (Core Heart Surgery) : Tách ChaosOrchestrator thành Facade Pattern (OrchestratorFacade + Engine) : Re-verify 49+ HITL/Audit tests
        Stage 5 (Web SPA Parity) : Nâng cấp Web SPA ngang hàng PySide6 : Triển khai Contract Testing & SSE partition retry
```

---

## 3. SRE Refactoring Sequence & Technical Governance

Following rigorous SRE risk minimization, refactoring is ordered strictly from **lowest blast-radius (leaf nodes) to highest blast-radius (core engine)**:

### Stage 1: Prune Dead Code (Zero Blast Radius)
- **Target:** Delete `chaosgen/ml/llm_advisor.py` (258 LOC).
- **Evidence:** Verified by `codebase-memory-mcp` graph trace (`callers_total: 0`). Superseded by `chaosgen/advisor/llm_advisor.py`.
- **Validation:** Run full test suite (`pytest`) to confirm zero import regressions.

### Stage 2: Consolidate Lower-Risk Domains (Observability & Intelligence)
- **Observability Domain (`chaosgen/observability/`):**
  - Consolidate `chaosgen/ingestion/`, `chaosgen/discovery/`, and `chaosgen/telemetry/`.
  - Include `chaosgen/bootstrap/` (545 LOC, `ObservabilityInstaller`) under `chaosgen/observability/provisioning/` (resolving the missing component gap).
- **Intelligence Domain (`chaosgen/intelligence/`):**
  - Consolidate `chaosgen/ml/` and `chaosgen/advisor/`.
  - Boundary: Input is `TelemetryDataset` / `CollectionWindow`; output is `AdvisorReport` containing ranked `FaultHypothesis` objects.
- **Hexagonal Boundary Protection:**
  - Preserve `chaosgen/ucal/` as a distinct translation port (`execution/translation/`) separate from concrete execution drivers (`execution/drivers/`), protecting the thesis's Hexagonal Architecture claims.

### Stage 3: Modularize CLI Monolith
- **Target:** Refactor `chaosgen/cli.py` (1,986 LOC, 31 commands).
- **Implementation:** Break into discrete Click subcommands under `chaosgen/cli/commands/` (`analyze.py`, `run.py`, `config.py`, `bootstrap.py`, etc.).
- **Risk:** Isolated from runtime orchestrator execution; tested via CLI functional tests.

### Stage 4: Orchestrator Facade Split (Core Engine Heart Surgery)
- **Target:** Refactor `chaosgen/orchestrator.py` (1,740 LOC God-Object).
- **Timing:** Executed **after** peripheral domains and CLI are stable.
- **Pattern:**
  - `OrchestratorFacade`: Thin public interface providing backwards-compatible API for GUI, API, and CLI.
  - `ExecutionEngine`: Pure FSM state transitions and background thread coordination.
  - `GovernanceAuditor`: Hook dispatcher for blast-radius assertions and append-only audit persistence.
- **Validation:** Symmetrical execution of the 49+ HITL audit test suite and live multi-node k3s cluster rehearsal (`Gate c`).

### Stage 5: Web SPA Feature Parity & Contract Testing
- Implement missing UI features under explicit API contract tests.
- Rehearse edge cases (FSM `MachineError` toasts, 422 blast-radius banners, SSE partition reconnection).

---

## 4. Phase 2 Web SPA Feature Backlog (Ideas Parking Lot)

> Record proposed Web UI features below. **Do not implement before Phase 2 officially opens.**

| Feature ID | Feature Name | Target Component | Description & Acceptance Criteria |
| :--- | :--- | :--- | :--- |
| **WEB-01** | Modular Settings Sub-tabs | `web/src/pages/SettingsPage.tsx` | Split monolithic settings view into dedicated sub-tabs: *Telemetry Endpoints*, *LLM & AI Providers*, *Chaos Invariant Policies*, and *Cluster Connection (Kubeconfig/Bastion)*. |
| **WEB-02** | Live Loki Streaming Console | `web/src/components/EventDrawer.tsx` | Add real-time log tailing modal filtering by active chaos target pod/namespace during the `INJECTING` state. |
| **WEB-03** | Interactive Topology Service Graph | `web/src/pages/TelemetryAdvisorPage.tsx` | Render visual node-edge service graph derived from `ServiceMap` in `DiscoveryReport`, highlighting anomalous services in red. |
| **WEB-04** | Dual-Session Approve Race Guard | `web/src/lib/api.ts` | Gracefully intercept 409 Conflict when another operator approves/rejects a pending experiment simultaneously, refreshing queue state without page reload. |
| **WEB-05** | Real-time Golden Signals Dashboard | `web/src/pages/EvaluationPage.tsx` | Visual charts for the 4 Golden Signals (Latency, Traffic, Errors, Saturation) comparing pre-chaos baseline vs post-chaos deviation. |

---

## 5. Phase 2A Completed Deliverables (September 2026 Milestone)

- [x] **Explicit run store (`run_id`) for history:** Implemented `chaosgen/storage/run_resolver.py` and `GET /v1/experiments/history` to aggregate audit events into unified run records with terminal outcomes (`PASS`, `FAIL`, `PARTIAL`, `HALTED`), resolving the orphan `[STARTED]` bug for web consumers.
- [x] **Orphan resource tracking & sweep (`.chaosgen/orphan_resources.json`):** Implemented `chaosgen/storage/orphan_store.py` with `ExclusiveFileLock` and `POST /v1/control/orphan-sweep` emitting `orphan_sweep` audit events.
- [x] **REST Route Inventory:** Implemented `GET /v1/catalog`, `POST /v1/catalog/{name}/queue` (with 409 guard), `GET/PUT /v1/settings` (with active experiment 409 guard and masked credentials), `GET /v1/audit/summary` (counted filter tabs), `POST /v1/experiments/run` (operator direct hatch with blast radius pre-validation), and `POST /v1/telemetry/analyze` (symmetrical 409 guard).
- [x] **Read-only SSE Event Stream:** Implemented `GET /v1/events/stream` streaming FSM state transitions, active run status, and ping heartbeats.
- [x] **React 18 + Vite + Tailwind Single-Page Application:** Built self-hosted SPA under `web/` inspired by Versus industrial incident console design:
  - TopBar compact Honesty Pill (`idle`, `pending_approval`, `injecting`, `rollback` + last outcome + Prom/Loki live connectivity).
  - Grouped Sidebar (Operations vs Observation).
  - 5-Column HITL Table with Origin badges (`AI Advisor` vs `Catalog`) and "Arm Injection — This is Not a Drill" confirmation modal.
  - Scenario Catalog with Amber 409 conflict replacement modal (`?force=true`).
  - Experiments Console with Emergency HALT button.
  - Audit Incident Timeline with counted filter tabs and 2-column Detail Modal (Narrative vs Hard Facts).
  - Evaluation Alignment view and Settings view.
- [x] **PySide6 Lifecycle Policy:** Formally archived in-place under `extras_require["gui"]` documented in `architecture/pyside6-lifecycle-policy.md`.
- [x] **Testing Rigor:** Automated unit & integration tests in `tests/test_api_sidecar.py` (30/30 passed) and Playwright E2E suite (`web/e2e/hitl-flow.spec.ts`).

---

## 6. Web UI Honesty Rehearsal Status (September 2026 - Unverified)

> **HONESTY REHEARSAL CONTRACT:**
> - **System of Record for Thesis Defense:** **PySide6 GUI (`chaosgen.gui.main`)** remains the sole verified, authoritative demo interface with 49+ automated checks and rigorous manual HITL rehearsal evidence.
> - **Web SPA (`web/`):** **FROZEN** in current read-mostly prototype state on `feat/api-layer-explore`. No new mutating routes or frontend features are to be added before thesis submission.
> - **Honesty Rehearsal Status on Web:** **UNVERIFIED / PENDING FULL REHEARSAL** (Explicitly **NOT** "Not-Applicable"). While backend API sidecar has 49/49 automated unit/integration tests passing, the Web UI has only completed a single happy-path PASS run (`frontend-pod-kill-verification`).
> - **Unverified Web UI Edge Cases (Technical Debt to be resolved post-defense):**
>   1. UI error toast/banner veracity when orchestrator encounters FSM state exceptions (`MachineError`).
>   2. Dual-approve race condition serialization across multiple browser sessions.
>   3. UI rendering of 422 Unprocessable Entity when an operator inputs an invalid target violating Blast Radius policies.
>   4. Dynamic SSE reconnection resilience when network partitions occur mid-run.
>   5. Settings reload mid-session consistency without application restart.
