# Phase 2 Feature Brainstorm: Web SPA Workspaces vs PySide6 GUI

**Skills applied:** `brainstorming`, `content-research-writer` (research + citations), codebase inventory via explore agent.  
**Reference products:** [LitmusChaos ChaosCenter](https://docs.litmuschaos.io/docs/3.17.0/introduction/features), [Chaos Mesh Dashboard](https://chaos-mesh.org/docs/), [Steadybit Experiment Editor](https://docs.steadybit.com/use-steadybit/experiments/design), [Steadybit Parallel Runs](https://steadybit.com/academy/steadybit-101/scheduling-automating-experiment-runs/).

**Status:** Design-only (Plan Mode). No implementation in this document.

---

## 0. Cross-Cutting Verdict

| Surface | Strength | Weakness |
|---|---|---|
| **Web SPA** | HTTP/SSE operator console: HITL table, history filters, Audit browser, Live Event Stream | Thin telemetry wizard; JSON-only inject; shallow Settings; no catalog CRUD |
| **PySide6 GUI** | Deep telemetry pipeline, structured multi-env inject form, catalog promote CRUD, stakeholder Evaluation copy | No Audit Trail browser; no SSE; history is local journals, not API ledger |

**Architecture constraint (today):** Orchestrator FSM is effectively **single active run** (`idle → pending_approval → injecting → verifying → rollback`). Suite helpers and `_requeue_pending_after_run` exist, but true multi-infra concurrent execution is **not** a first-class product feature yet — it must be designed deliberately (see §3).

---

## 1. Telemetry & Advisor

### 1.1 What Web has today (`TelemetryAdvisorPage.tsx`)
- Lookback hours; LLM provider select; **Analyze Telemetry**
- 409 force-replace banner for queue conflicts
- HITL table (scenario, target, faults, origin/confidence, Arm & Approve / Reject)
- Reject All; arming modal ("CONFIRM & INJECT")
- APIs: `/v1/telemetry/analyze`, `/v1/pending*`, status refresh

### 1.2 What GUI has today (`advisor_view.py` + analysis pipeline)
- Full wizard: Live vs Offline export; Prom/Loki URLs; absolute/relative time range
- Guided metric tree (Select all / Deselect all); Check connection; Test LLM
- Advanced ML knobs (K, z-score, contamination, ranker weights, blast limits)
- Step tabs: **Evidence**, **Triage**, **Scenarios**
- Promote to catalog; Export report; New analysis

### 1.3 Pending Approvals vs Execution Queue (recommendation: **BOTH**)

| Concept | Role | Analogy |
|---|---|---|
| **Pending Approvals (HITL Gate)** | Human judgment before any fault is authorized. AI hypotheses + catalog-staged scenarios wait here. | Steadybit / Litmus "review before run"; ChaosGen `pending_experiments` |
| **Execution Queue (Scheduler)** | Already authorized jobs waiting for a free concurrency slot / target driver. Manual hatch + approved HITL items land here. | Steadybit schedule + parallel-run toggle; Litmus workflow steps |

**Why both (not pick one):**
1. Mixing "not yet trusted" and "trusted but waiting for capacity" in one list causes SRE errors (approve vs dequeue confusion).
2. Thesis narrative: **AI proposes → Human gates → System schedules** maps cleanly to two queues.
3. Concurrent multi-infra requires an execution scheduler with `max_concurrent_experiments`; HITL must stay separate.

**UX sketch:**
- Tab A — *Pending Approvals*: Arm / Reject / Reject all / Peek rationale
- Tab B — *Execution Queue*: priority, target infra badge, ETA, Cancel / Promote-to-front / concurrency slots used `2/3`

### 1.4 Brainstorm — beyond current Web
- Port GUI Evidence + Triage panes (or PeekPanel equivalents)
- Live/export source toggle; Prom/Loki connectivity card (reuse Settings)
- Guided metric selection (select/deselect all)
- Anomaly attribution chips (chaos-induced vs organic)
- Chat Action Cards → Pending Approvals (already planned Stage 2)
- Export analysis report (PDF/Markdown)
- Non-goal this slice: full agent harness / autonomous tool loops

---

## 2. Scenario Catalog

### 2.1 Web today (`CatalogPage.tsx`)
- Search; architecture filter; card grid; target/namespace overrides; Stage for HITL; 409 modal
- **No** fault-type filter; **No** Builtin/Promoted source filter; **No** CRUD on promoted; **No** sort beyond default

### 2.2 GUI today (`scenario_catalog_view.py`)
- Architecture + fault type + source (All/Builtin/Promoted) + search
- YAML detail pane; Add to Approval Queue; **Edit promoted** / **Delete promoted**

### 2.3 Are filter + sort enough?
**No.** Catalog must be a **library + lifecycle**, not only a picker.

| Need | Priority | Notes |
|---|---|---|
| Filters: arch, fault type, source, tags, infra suitability | P0 | Match GUI + Web card overrides |
| Sort: name, confidence (if AI-promoted), recently used, severity | P1 | Litmus ChaosHub pattern |
| CRUD for **promoted** only (builtin read-only) | P0 parity | GUI already has edit/delete; Web needs `POST /v1/catalog/{name}/promote`, `PUT`, `DELETE` |
| Clone builtin → draft promoted | P1 | Safe authoring path |
| Version / diff of promoted YAML | P2 | Compliance |
| Favorites / recently used | P2 | Operator speed |
| Validate before queue (AST + blast preview) | P0 | Align with UCAL workbench |
| Bulk stage selected cards | P1 | Select/deselect |

**Open-source cue:** Litmus ChaosHub (public/private hubs, templates) + Chaos Mesh experiment list filters by namespace/type/status.

---

## 3. Experiments Console

### 3.1 Web today — why it feels "sparse"
- Only: Operator Hatch (raw JSON), Emergency HALT, History filter tabs + table
- Feels like a **run ledger / report strip**, not an experiment designer
- No select/deselect on history; no export; no delete; no structured form

### 3.2 GUI today — the real inject surface
- Env matrix: K8s / Docker Compose / Bare Metal / Cloud VM / Serverless
- Connect panels + Test connection; multi-fault rows; multi-service targets
- Dry-run; Preview JSON; Create Experiment; staged catalog card
- Lifecycle strip; HALT only when FSM active; history as list → OUTPUT log

### 3.3 History vs Evaluation (your guess is correct)
| Surface | Nature |
|---|---|
| **Experiments History** | Operational run ledger: who ran what, outcome (`PASS/FAIL/PARTIAL/HALTED`), path (`cli`/`api`/`api_halt`) |
| **Evaluation & Alignment** | Analytical **report**: expectation vs reality, Isolation Forest alignment, stakeholder narrative |

### 3.4 History interactions to add (brainstorm)
- Row select / Select all / Deselect all
- Export CSV / JSONL (filtered set)
- Soft-delete or archive (never destroy audit immutability — prefer hide from UI with `archived` flag, keep JSONL)
- Re-run / Clone into Hatch or Execution Queue
- Open in PeekPanel → link to Audit events + Verdict
- Compare two runs (diff outcomes)

### 3.5 Multi-fault × multi-service × multi-infra (design)

```mermaid
flowchart LR
  Designer["Experiment Designer Suite"] --> Validate["AST + Blast Radius + Target Probe"]
  Validate --> HITL{"Needs HITL?"}
  HITL -->|AI or policy| Pending["Pending Approvals"]
  HITL -->|Manual trusted + policy OK| ExecQ["Execution Queue"]
  Pending -->|Approve| ExecQ
  ExecQ --> Scheduler["Concurrency Scheduler max_n"]
  Scheduler --> Workers["Per-infra Driver Workers"]
  Workers --> Progress["Per-run Progress Timeline"]
```

**Progress UX (Steadybit / Chaos Mesh pattern):**
- Per-run timeline: Queued → Preflight → Injecting (per fault step) → Verifying → Rollback → Terminal
- Suite view: N runs across targets with progress bars + drill-down
- Global + Target-scoped HALT

**Can we run many experiments on many infrastructures at once?**
- **Product goal: Yes** (your requirement).
- **Today: No** (single FSM active run).
- **Proposed model (Hub-and-Spoke):**
  1. Keep a **control-plane FSM** for policy/HITL.
  2. Add **execution workers** per infra context (K8s cluster A, Docker host B, …) with independent local failsafe rollback.
  3. Setting: `max_concurrent_experiments` (global) + optional per-infra caps.
  4. Manual Hatch → **Execution Queue** (not silent inject) when slots full; optional "force immediate if slot free".
  5. Cross-infra blast matrix must block unsafe pairs (shared DB / prod tag).

**Open-source cues:**
- Steadybit: timeline editor, parallel actions in lanes, **"Run Experiments in Parallel"** toggle, emergency stop, preflight webhooks.
- Litmus: chaos workflow with parallel faults + probes + resiliency score.
- Chaos Mesh: workflow DAG, live status, event timeline.

### 3.6 Additional Experiments brainstorm
- Dry-run / target resolve preview (how many pods/containers hit)
- Hypothesis field + expected steady-state checks (probes)
- Schedule / cron (P2)
- Suite templates ("GameDay pack")
- Concurrency dashboard widget on TopBar (`2/3 slots`)

---

## 4. Audit Trail

### 4.1 What it is (not the same as Experiments History)
| | Experiments History | Audit Trail |
|---|---|---|
| **Question answered** | "Did the run pass/fail?" | "Who authorized what, under which path, with which blast/policy refs?" |
| **Grain** | One row per experiment run | Append-only events (queued, approved, halted, settings changed, sweep…) |
| **Immutability** | Operational ledger (may soft-archive) | Compliance log (append-only JSONL; no hard delete) |
| **Web today** | Outcome filters + actor/path columns | Summary tabs + narrative vs provenance modal |
| **GUI today** | Local journals / OUTPUT | **No browser** — only forces `audit_actor` before actions |

### 4.2 Interactions to add
- Select / multi-select for **export only** (not delete)
- Export JSONL / CSV filtered by actor, path_used, infra, time range
- Deep link: Audit event → Experiment run → Verdict PeekPanel
- Retention policy UI (display-only; backend retention job later)
- Integrity badge (hash chain / count mismatch warning) — P2 thesis-friendly

### 4.3 Brainstorm extras
- Diff "AI narrative" vs "hard facts" already started — promote to Stage 3 PeekPanel
- Alert when `path_used` is missing or actor empty
- Filter: `api_halt` vs `cli` vs `api_hitl` (honesty for thesis demos)

---

## 5. Evaluation & Alignment (non-tech operators)

### 5.1 Web today
- Latest verdict card + raw JSON — **dev-centric**

### 5.2 GUI today
- Headline / claim / plain-language summary / where to improve
- Isolation Forest alignment block — closer to stakeholder language

### 5.3 Brainstorm for non-tech operators
- **"Traffic light" resilience score** (Litmus resiliency score pattern): Green / Amber / Red with one sentence
- **"What we expected" / "What happened" / "What to do next"** three cards (GUI already sketches this)
- Glossary tooltips (SLI, blast radius, steady state) — avoid jargon in primary line
- "Explain this verdict" → opens AI Chat with verdict context preloaded
- Printable one-pager / share link for GameDay facilitators
- Avoid dumping raw JSON as the primary view (collapse under "Technical details")

---

## 6. Settings (modular)

### 6.1 Web today — sparse modules
- Operator name, developer mode, LLM provider/model, blast spinboxes, orphan sweep

### 6.2 GUI today — modular groups
- Telemetry endpoints + packs; architecture/environment profile
- Connect: Kubernetes, Docker, Broker, Toxiproxy
- Secrets / Ollama URL / cloud keys; Clear All Keys

### 6.3 Brainstorm — modular Settings IA
1. **Identity & Safety** — operator, gateway secret, audit actor required, max concurrency
2. **Telemetry** — Prom/Loki URLs, packs, namespaces, connection test
3. **Infrastructure Connect** — tabs per driver (K8s / Docker / Cloud / Host) with Test connection
4. **AI Providers** — Ollama/OpenAI/Anthropic/Groq + Chat defaults
5. **Chaos Policy** — blast radius, allowlists, prod double-confirm
6. **Maintenance** — orphan sweep, retention, export diagnostics

Pattern mirrors Litmus "Environments" + Chaos Mesh namespace scoping.

---

## 7. Live Event Stream — is it useful?

### 7.1 Yes, if repositioned (not a toy log)
**Today:** SSE drawer of FSM/state events; invalidates React Query caches.

**Value when done right (Chaos Mesh event timeline / Steadybit live run view):**
1. **Safety awareness** — inject/rollback transitions visible without refreshing pages
2. **Cache coherence** — drives TopBar honesty pill + pending/history refresh
3. **Incident narrative** — correlates with Audit + History during GameDays
4. **Multi-run progress** — once concurrency exists, stream is the only sane UX

### 7.2 Brainstorm upgrades
- Filter by run_id / infra / severity
- Pin "active runs" strip above chat/events
- Correlate click → PeekPanel for that run
- Mute noise (heartbeats collapsed)
- If concurrency ships: **Event Stream becomes mandatory**; if not, keep as SRE "flight recorder" but demote from primary nav to TopBar utility

**Dual-side:** Without structured progress, Event Stream feels redundant with History. With multi-run + HALT, it becomes the cockpit heartbeat.

---

## 8. Prioritized backlog implications for Phase 2 plan

### P0 (parity + thesis identity)
- Split **Pending Approvals** vs **Execution Queue** (UI + API semantics)
- Experiments Designer (port GUI form patterns, not raw JSON only)
- Catalog promoted CRUD + richer filters
- Settings modular sections (Connect + Telemetry + Identity)
- Evaluation plain-language layer
- AI Chat Action Cards → Pending (already Stage 2)

### P1
- History select/export/re-run; Audit export; PeekPanel narrative vs facts
- Progress timeline for active runs
- `max_concurrent_experiments` setting + scheduler (backend FSM evolution)

### P2 / later
- Cron schedules; GameDay packs; agent harness; hash-chained audit

---

## 9. Open decision for Operator (brainstorming gate) — SUPERSEDED BY MASTER §0

Concurrency choice is now **G2** in [`architecture/phase2-web-spa-plan.md`](../phase2-web-spa-plan.md) §0.

**Options (unchanged):**
- **(A)** UX + queue model designed for multi-run, but backend still serial (document real workers as Phase 2B)  
- **(B)** Implement real multi-infra concurrent workers + `max_concurrent_experiments` in this Phase 2  
- **(C)** Serial only; Execution Queue is FIFO feeding the single FSM  

**Status:** UNLOCKED until Operator replies. Recommended: **(A)**. Do not interpret silence as approval of **(B)**.
