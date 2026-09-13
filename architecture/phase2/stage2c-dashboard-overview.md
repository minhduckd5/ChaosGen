# Stage 2c Detailed Technical Specification: Dashboard Overview Tab

> **Status:** AUTHORIZED 2026-09-13 (`gogo 2c`) — implementing.  
> Insert between Stage 2b (complete) and Stage 3 (PeekPanel).

---

## 0. Pre-spec clarifications (Operator / Claude double-check)

### 0.1 Honesty Pill — already built

**Verdict: YES — implemented.** Plan §5.1 “Dashboard = TopBar Honesty Pill” was delivered in Stage 1 chrome; Stage 1 evidence under-documented it (only called out Infra Context Switcher).

**Raw source** (`web/src/components/TopBar.tsx`) — style map + pill UI:

```63:120:web/src/components/TopBar.tsx
  const getStateStyle = (s: FsmState) => {
    switch (s) {
      case 'idle':
        return 'bg-zinc-800 text-zinc-300 border-zinc-700';
      case 'pending_approval':
        return 'bg-amber-950/80 text-amber-300 border-amber-600 animate-pulse';
      case 'injecting':
        return 'bg-rose-950/80 text-rose-300 border-rose-600 animate-pulse font-semibold';
      case 'steady_state_check':
        return 'bg-blue-950/80 text-blue-300 border-blue-600 animate-pulse';
      case 'verifying':
        return 'bg-purple-950/80 text-purple-300 border-purple-600 animate-pulse';
      case 'rollback':
        return 'bg-orange-950/80 text-orange-300 border-orange-600 animate-pulse font-semibold';
      default:
        return 'bg-zinc-800 text-zinc-400 border-zinc-700';
    }
  };
  // ...
        {/* Compact Honesty Pill */}
        <div className="flex items-center gap-2 px-3 py-1 rounded-full ...">
          {/* FSM state uses getStateStyle(state); live from api.getStatus */}
```

Five plan-named states are explicit `case` arms; plus `steady_state_check`. Dot color encodes idle / pending_approval / injecting / other.

### 0.2 `GET /v1/discovery/map` contradiction — LOCKED OUT OF SCOPE

Fresh grep (post-correction) on `architecture/phase2-web-spa-plan.md`:

```text
152:| ... | GET /v1/discovery/map | **[FUTURE PROPOSAL / OUT OF SCOPE]** ...
158:| **SRE** | **Honesty Truth-Table Pill** | ... | **[IMPLEMENTED]** In `TopBar.tsx`. ...
182:  - `GET /v1/discovery/map` **`[FUTURE PROPOSAL / OUT OF SCOPE]`** - ... Corrected 2026-09-13...
```

**Line-number note:** Claude’s earlier self-grep (~L128 / ~L158) was against an older file revision. After Stage 2b/2c doc edits, the capability-matrix OUT OF SCOPE row is **L152**; the former conflicting §5.1 “NEW - Backend Needed” line is now **L182** and was rewritten to OUT OF SCOPE (no remaining “Backend Needed” on discovery/map). L158 today is the Honesty Pill **IMPLEMENTED** row — not the discovery conflict.

**Stage 2c decision:** `GET /v1/discovery/map` is **not** in this slice.
---

## 1. Context & Blast Radius

- **Domain:** SRE operator cockpit / first viewport after login.
- **Why now:** Plan §5.1 treated “Dashboard” as Honesty Pill only; Operator now wants an explicit **Main Dashboard tab** for overview before Stage 3 audit depth.
- **Blast radius:**
  - New **read-heavy** page + sidebar/route wiring.
  - **One** existing mutating action reused: `POST /v1/halt` (already Stage 2a: `api_halt`, gateway secret, ConfirmDialog).
  - **No** new mutate routes. **No** chat. **No** discovery backend.
- **Thesis alignment:** Overview supports “AI Assistant for Chaos Engineering” by surfacing pending HITL + live FSM before the operator opens Copilot / Advisor.

---

## 2. Product deliverable

### 2.1 Route & nav

| Item | Spec |
|------|------|
| Path | `/` (index) → **`DashboardPage`** (replace current redirect-to-`/telemetry`) |
| Alias | `/dashboard` optional redirect to `/` |
| Sidebar | New first nav item under **Operations**: **Dashboard** (icon: `LayoutDashboard` or similar) |
| Default landing | `/` opens Dashboard (not Telemetry) |

### 2.2 Page composition (single job: overview)

First viewport / page sections (no card clutter beyond interactive HALT / pending CTA):

1. **FSM & health strip** (page-level, complements TopBar pill)
   - Current `state` from `GET /v1/status`
   - **Active run detail (Claude addendum):** when `state ∈ {injecting, verifying, rollback, steady_state_check}`, render `target`, `fault_types`, `elapsed_seconds` (and name/run_id) from the same `GET /v1/status` payload (`active_run` object). Enrich status response if fields were missing — still one existing route, no new endpoint.
   - Sidecar liveness: `GET /health`
   - Prom/Loki configured or last check: prefer `GET /v1/telemetry/ready` (+ optional reuse of check already in TopBar — do not double-hammer; share query keys)
2. **Pending HITL summary**
   - Count + up to 3 pending names from `GET /v1/pending`
   - CTA link → `/telemetry` (Arm & Approve lives there)
3. **Recent runs (N=5–10)**
   - From `GET /v1/experiments/history` — name, outcome, actor, `path_used`, started_at
   - Link → `/experiments`
4. **Emergency HALT**
   - Reuse `ConfirmDialog` danger mode + `api.halt(targetScope)` (Stage 2a)
   - Scope options: global vs active infra (same as Experiments)
   - **No** new mutate APIs

### 2.3 Explicit non-goals

- Service topology / `GET /v1/discovery/map`
- New AI analysis trigger on Dashboard
- Approve / reject / catalog queue / settings PUT from Dashboard
- Replacing Honesty Pill
- Stage 3 PeekPanel

---

## 3. API inventory (prefer EXISTING)

| Capability | Route | Class |
|------------|-------|-------|
| Liveness | `GET /health` | `[EXISTING]` |
| FSM / active run | `GET /v1/status` | `[EXISTING]` |
| Pending queue | `GET /v1/pending` | `[EXISTING]` |
| Run history | `GET /v1/experiments/history` | `[EXISTING]` |
| Telemetry configured | `GET /v1/telemetry/ready` | `[EXISTING]` |
| Live Prom/Loki probe | `POST /v1/telemetry/check` | `[EXISTING]` — optional; prefer shared React Query key with TopBar |
| Emergency HALT | `POST /v1/halt?target_scope=` | `[EXISTING]` — Stage 2a semantics (`path_used=api_halt`, scope metadata-only) |
| Discovery map | `GET /v1/discovery/map` | **`[FUTURE / OUT OF SCOPE]`** — not in 2c |

---

## 4. Target files (implementation — only after authorize)

| Action | Path |
|--------|------|
| CREATE | `web/src/pages/DashboardPage.tsx` |
| MODIFY | `web/src/App.tsx` — index → Dashboard; optional `/dashboard` |
| MODIFY | `web/src/components/Sidebar.tsx` — Dashboard nav first |
| REUSE | `web/src/components/ConfirmDialog.tsx`, `web/src/lib/api.ts`, `InfraContext` |
| DOCS | `architecture/phase2/stage2c-verification-evidence.md` (after build) |
| NO CHANGE | `chaosgen/api/routes/*` (unless a tiny read bug is found — out of nominal scope) |

---

## 5. UX / SRE constraints

- TanStack Query only; reuse keys `['status']`, `['pending']`, `['history']`, `['telemetry-ready']` to coalesce with TopBar / other pages.
- HALT: ConfirmDialog + arm checkbox; attach gateway secret via existing `api.ts` mutating headers.
- Honesty: Dashboard must not imply scoped halt is real FSM partitioning (G2=A — metadata only).
- Empty states: idle + 0 pending + 0 runs = calm “system clear” copy, not fake charts.

---

## 6. Verification plan (post-authorize)

1. `npm run build` EXIT 0  
2. Manual / Playwright smoke later in Stage 4: open `/` → see FSM, pending, history, HALT dialog  
3. Pytest: no new backend tests required if no Python changes; if App mount regression feared, optional SPA static smoke already in sidecar  
4. Evidence pack: `stage2c-verification-evidence.md` with raw grep for `/dashboard` / `DashboardPage` + screenshot optional  

---

## 7. Resilience & rollback (&lt; 60s)

- **Hypothesis:** Dashboard is presentation-only except HALT; failure of page must not break HITL or chat.  
- **Rollback:** Delete `DashboardPage.tsx`; restore `App.tsx` index → `/telemetry`; remove Sidebar link. Revert docs. No DB migration.  
- **Blast radius:** UI-only + existing halt path.

---

## 8. Gate discipline

| Todo id | Meaning |
|---------|---------|
| `stage_2c_dashboard_overview` | This spec — **WAIT GATE** until Operator authorize |
| Stage 3 / 4 | Remain WAIT; do not start from 2c creep |

**Pros of inserting 2c before Stage 3**
- Gives operators a true landing overview before deep audit/PeekPanel work.
- Uses only existing APIs → low backend risk.

**Cons**
- Slight delay of Stage 3.
- Risk of Dashboard growing into a second Telemetry page if scope creeps (mitigate via §2.3 non-goals).

---

## STOP

Authorized and implemented 2026-09-13. Evidence: `architecture/phase2/stage2c-verification-evidence.md`.
