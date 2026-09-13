# Stage 3 Detailed Technical Specification: Contextual PeekPanel & Multi-Domain Audit Console

## 1. Context & Blast Radius Analysis
- **Domain Scope:** SRE Incident Investigation, Audit Compliance, Multi-Infrastructure Observability.
- **Target Files to Modify/Create:**
  - `web/src/components/PeekPanel.tsx` (Contextual sliding drawer for in-place investigation)
  - `web/src/components/NarrativeVsFactsDiff.tsx` (Side-by-side reconciliation of LLM reasoning vs. hard telemetry metrics)
  - `web/src/pages/AuditPage.tsx` (Multi-target timeline with actor and path_used filters)
  - `web/src/pages/EvaluationPage.tsx` (Verdict alignment console linking directly into PeekPanel)
  - `web/src/types.ts` (Enriched Audit and Verdict interfaces)
- **Blast Radius:**
  - Zero backend mutations; purely reads from existing audit JSONL (`/v1/audit/recent`, `/v1/audit/summary`) and verdict state (`/v1/verdict/last`).

---

## 2. Technical Blueprint & Concrete Implementations

### A. Contextual PeekPanel Drawer (`web/src/components/PeekPanel.tsx`)
Rather than opening disruptive full-screen modals that strip away operator context, the PeekPanel slides in from the right edge, allowing operators to inspect incident details, raw JSON manifests, and logs side-by-side with active tables.

```typescript
// File: web/src/components/PeekPanel.tsx
import React, { ReactNode } from 'react';

export interface PeekPanelProps {
  isOpen: boolean;
  onClose: () => void;
  title: string;
  badge?: {
    text: string;
    variant: 'neutral' | 'success' | 'warning' | 'danger';
  };
  children: ReactNode;
  width?: 'md' | 'lg' | 'xl';
}

const WIDTH_CLASSES = {
  md: 'max-w-md',
  lg: 'max-w-xl',
  xl: 'max-w-3xl',
};

const BADGE_VARIANTS = {
  neutral: 'bg-slate-800 text-slate-300 border-slate-700',
  success: 'bg-emerald-950/60 text-emerald-300 border-emerald-800',
  warning: 'bg-amber-950/60 text-amber-300 border-amber-800',
  danger: 'bg-red-950/60 text-red-300 border-red-800',
};

export const PeekPanel: React.FC<PeekPanelProps> = ({
  isOpen,
  onClose,
  title,
  badge,
  children,
  width = 'lg',
}) => {
  if (!isOpen) return null;

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-black/40 backdrop-blur-sm transition-opacity">
      <div
        className={`w-full ${WIDTH_CLASSES[width]} h-full bg-slate-900 border-l border-slate-800 shadow-2xl flex flex-col transform transition-transform duration-200 ease-in-out`}
      >
        {/* Header */}
        <div className="p-4 border-b border-slate-800 flex items-center justify-between bg-slate-950/60">
          <div className="flex items-center gap-2.5">
            <h3 className="font-semibold text-slate-100 text-sm tracking-wide">{title}</h3>
            {badge && (
              <span className={`px-2 py-0.5 rounded text-xs border font-mono ${BADGE_VARIANTS[badge.variant]}`}>
                {badge.text}
              </span>
            )}
          </div>
          <button
            onClick={onClose}
            className="p-1 text-slate-400 hover:text-slate-100 rounded hover:bg-slate-800 transition-colors"
            title="Close drawer (Esc)"
          >
            ✕
          </button>
        </div>

        {/* Scrollable Content Body */}
        <div className="flex-1 overflow-y-auto p-4 space-y-4">
          {children}
        </div>
      </div>
    </div>
  );
};
```

---

### B. Narrative vs. Hard Facts Reconciliation Component
SREs require absolute transparency between what an LLM hypothesized and what the physical telemetry recorded.

```typescript
// File: web/src/components/NarrativeVsFactsDiff.tsx
import React from 'react';

export interface IncidentReconciliationProps {
  hypothesis: {
    rationale: string;
    expected_degradation: string;
    confidence: number;
  };
  telemetryFacts: {
    sli_status: 'HEALTHY' | 'DEGRADED' | 'BREACHED';
    measured_latency_p99: string;
    error_rate_percentage: string;
    steady_state_recovered: boolean;
    duration_actual: string;
  };
}

export const NarrativeVsFactsDiff: React.FC<IncidentReconciliationProps> = ({
  hypothesis,
  telemetryFacts,
}) => {
  return (
    <div className="grid grid-cols-2 gap-3 text-xs font-mono">
      {/* Left Column: LLM Reasoning */}
      <div className="p-3 bg-slate-950/80 rounded border border-indigo-900/40">
        <div className="font-semibold text-indigo-400 uppercase tracking-wider mb-2 flex items-center gap-1.5">
          <span className="w-2 h-2 rounded-full bg-indigo-500" />
          AI Hypothesis (Narrative)
        </div>
        <div className="space-y-2 text-slate-300">
          <div>
            <span className="text-slate-500 block">Rationale:</span>
            <p className="mt-0.5 text-slate-200">{hypothesis.rationale}</p>
          </div>
          <div>
            <span className="text-slate-500 block">Expected Behavior:</span>
            <p className="mt-0.5 text-slate-200">{hypothesis.expected_degradation}</p>
          </div>
          <div className="pt-1 text-slate-400">
            Confidence: <span className="text-indigo-300 font-bold">{(hypothesis.confidence * 100).toFixed(0)}%</span>
          </div>
        </div>
      </div>

      {/* Right Column: Ground Truth Telemetry */}
      <div className="p-3 bg-slate-950/80 rounded border border-emerald-900/40">
        <div className="font-semibold text-emerald-400 uppercase tracking-wider mb-2 flex items-center gap-1.5">
          <span className="w-2 h-2 rounded-full bg-emerald-500" />
          Ground Truth (Hard Facts)
        </div>
        <div className="space-y-1.5 text-slate-300">
          <div className="flex justify-between">
            <span className="text-slate-500">SLI Posture:</span>
            <span className={telemetryFacts.sli_status === 'HEALTHY' ? 'text-emerald-400 font-bold' : 'text-red-400 font-bold'}>
              {telemetryFacts.sli_status}
            </span>
          </div>
          <div className="flex justify-between">
            <span className="text-slate-500">P99 Latency:</span>
            <span className="text-slate-200">{telemetryFacts.measured_latency_p99}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-slate-500">Error Rate:</span>
            <span className="text-slate-200">{telemetryFacts.error_rate_percentage}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-slate-500">Steady State Restored:</span>
            <span className={telemetryFacts.steady_state_recovered ? 'text-emerald-400' : 'text-amber-400'}>
              {telemetryFacts.steady_state_recovered ? 'YES' : 'NO / DRIFT'}
            </span>
          </div>
          <div className="flex justify-between">
            <span className="text-slate-500">Actual Duration:</span>
            <span className="text-slate-200">{telemetryFacts.duration_actual}</span>
          </div>
        </div>
      </div>
    </div>
  );
};
```

---

### C. Multi-Domain Audit Timeline Filter Bar (`web/src/pages/AuditPage.tsx`)
Provides deterministic filtering across three orthogonal dimensions:
1. **Target Infrastructure:** `All`, `Kubernetes`, `Docker Compose`, `Cloud FaaS`.
2. **Actor & Channel:** `All`, `Web SPA`, `CLI Operator`, `Automated Pipeline`.
3. **Audit Event Type:** `All`, `HITL Approval`, `Direct Execution`, `Emergency HALT`, `Orphan Sweep`.

---

## 3. Resilience Verification & Blast Radius Rollback Plan
- **Verification Directive:**
  - Verify clicking an audit log entry in `AuditPage.tsx` smoothly triggers `PeekPanel` with no full-page reloads.
  - Verify that switching filter tabs instantaneously updates the table view via TanStack Query client-side filtering without extra network overhead.
- **Rollback Target (< 60s):**
  - Git revert `web/src/pages/AuditPage.tsx` and `web/src/components/PeekPanel.tsx`.

---

## 4. Mandatory evidence gates (Claude review — 2026-09-13)

> **Status:** AUTHORIZED 2026-09-13 (`gogo 3`) — implementing. Gates 1–4 mandatory in evidence.

### Gate 1 — `PathUsed` enum is source of truth for filters

**Do not invent filter values from memory.** Paste from `chaosgen/storage/audit.py` (verified 2026-09-13):

```python
PathUsed = Literal[
    "ai_hitl",
    "api_hitl",
    "api_halt",
    "api_config",
    "operator_direct",
    "skip_gatekeeper",
    "cli_approve_all_force",
    "module_direct",
]
```

Also filterable `EventType` (same file):

```python
EventType = Literal[
    "queued", "approved", "rejected",
    "inject_started", "inject_finished", "rollback",
    "hatch_used", "orphan_sweep",
]
```

**UI label ↔ value map (required in evidence):**

| UI label (example) | `path_used` value |
|--------------------|-------------------|
| HITL (AI / API) | `ai_hitl`, `api_hitl` |
| Direct Execution | `operator_direct`, `module_direct` |
| Emergency HALT | `api_halt` |
| Config / Settings | `api_config` |
| CLI force-approve | `cli_approve_all_force` |
| Skip gatekeeper | `skip_gatekeeper` |

Every `PathUsed` member must appear in at least one filter option (or an explicit “Other / Advanced” multi-select). No phantom values that are not in the enum.

### Gate 2 — Zero backend mutations (route inventory after Stage 3)

Re-run Stage 1 PowerShell / `rg` route inventory after implementation. Assert:

- Stage 3 introduces **no new** `POST`/`PUT`/`PATCH`/`DELETE` under `chaosgen/api/routes/`.
- Any new bindings (if any) are **GET-only**.
- UI may only call existing: `GET /v1/audit/recent`, `GET /v1/audit/summary`, `GET /v1/verdict/last` (+ existing read helpers already used elsewhere).

### Gate 3 — NarrativeVsFactsDiff join key + unpaired honesty

| Rule | Requirement |
|------|-------------|
| Join key | **`run_id`** primary (audit event ↔ verdict / history row). Fallback only if both sides share identical `experiment_name` **and** timestamps within a documented window — prefer fail-open to unpaired over fuzzy match. |
| Unpaired | If no matching ground-truth row: show **“No matching telemetry / verdict for this run_id”** — **never fabricate** latency/error-rate numbers. |
| Evidence | One unit/UI test or documented fixture for unpaired case. |

### Gate 4 — Export respects active filters

JSONL/CSV export MUST serialize **only the currently filtered row set** (infra + actor/channel + path_used/event + time range if present). Must not dump full on-disk audit file on every click. Evidence: short note + optional test that filter `path_used=api_halt` export count equals filtered table count.

### Pros / cons of this discipline

- **Pros:** Prevents silent compliance filter bugs; keeps Audit read-only claim auditable like Stage 1 inventory.
- **Cons:** Slightly more evidence text than a pure UI stage; worth it for audit surfaces.

---

## STOP

**IMPLEMENTED 2026-09-13** (`gogo 3`). Evidence: [`stage3-verification-evidence.md`](./stage3-verification-evidence.md)  
(Gates 2+3 evidence **amended** same day: full route totals 25/12; unpaired RTL test `npm test` 2 passed).  
Await Operator/Claude review before **`gogo 4`**.
