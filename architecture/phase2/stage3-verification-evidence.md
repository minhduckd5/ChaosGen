# Stage 3 Verification Evidence (Raw — 2026-09-13)

Stage 3 = Contextual PeekPanel + Multi-domain Audit Console + NarrativeVsFactsDiff.  
**Stage 4 NOT started.**

Branch: `feat/api-layer-explore` after Stage 3 implementation.  
Skill applied: `test-driven-development` discipline via Gates 1–4 evidence (no new backend surface).

---

## Scope delivered

| Item | Evidence |
|------|----------|
| `PeekPanel` sliding drawer | `web/src/components/PeekPanel.tsx` |
| `NarrativeVsFactsDiff` (`joinKey=run_id`, unpaired honesty) | `web/src/components/NarrativeVsFactsDiff.tsx` |
| `PATH_USED_VALUES` / filter groups covering full enum | `web/src/lib/auditEnums.ts` |
| AuditPage 3-axis filters + PeekPanel + filtered export | `web/src/pages/AuditPage.tsx` |
| EvaluationPage PeekPanel link | `web/src/pages/EvaluationPage.tsx` |
| **No new backend mutating routes** | Gate 2 inventory below |

---

## Gate 1 — PathUsed / EventType re-verified at implement time

**Claude line-drift requirement:** re-run source dump on `chaosgen/storage/audit.py` at evidence time (not trust Gate 1 table alone).

Command:

```text
python scratch/_dump_audit_enums.py
rg -n "PathUsed|EventType" chaosgen/storage/audit.py
```

Raw dump (working tree, 2026-09-13 implement evidence):

```text
=== File: H:\Project\AIO-Chaos-Tool\chaosgen\storage\audit.py
=== Lines 34-53 (EventType + PathUsed Literal blocks)
34:EventType = Literal[
35:    "queued",
36:    "approved",
37:    "rejected",
38:    "inject_started",
39:    "inject_finished",
40:    "rollback",
41:    "hatch_used",
42:    "orphan_sweep",
43:]
44:PathUsed = Literal[
45:    "ai_hitl",
46:    "api_hitl",
47:    "api_halt",
48:    "api_config",
49:    "operator_direct",
50:    "skip_gatekeeper",
51:    "cli_approve_all_force",
52:    "module_direct",
53:]
```

`rg` hits:

```text
34:EventType = Literal[
44:PathUsed = Literal[
109:    event_type: EventType
110:    path_used: PathUsed
179:    event_type: EventType,
180:    path_used: PathUsed,
243:        event_type: EventType,
244:        path_used: PathUsed,
```

**UI ↔ enum map (locked in `web/src/lib/auditEnums.ts`):**

| UI filter group id | `path_used` values |
|--------------------|--------------------|
| `hitl` | `ai_hitl`, `api_hitl` |
| `direct` | `operator_direct`, `module_direct` |
| `halt` | `api_halt` |
| `config` | `api_config` |
| `cli_force` | `cli_approve_all_force` |
| `skip_gk` | `skip_gatekeeper` |
| `all` | all 8 members |

**Assert:** every `PathUsed` member appears in exactly one group; no phantom values. EventType filter options = all 8 Literal members.

**Note:** working-tree `audit.py` still has Stage-2a delta `+ "api_halt"` vs last commit — Gate 1 dump uses **current** file so UI filters include `api_halt`.

---

## Gate 2 — Zero backend mutations (Stage 3) — full route inventory

**Standard (same as Stage 1 / 2b):** re-run PowerShell inventory over **entire** `chaosgen/api/routes/`, report totals, compare to post-Stage-2b/2c baseline (**25** canonical, **12** `include_router`). Stage 2c enriched `GET /v1/status` payload only — no new route.

Command (Stage 1 script; empty path allowed so `POST /v1/chat` `""` is counted):

```powershell
$files = Get-ChildItem -Path "chaosgen\api\routes" -Filter "*.py" |
  Where-Object { $_.Name -ne "__init__.py" }
foreach ($f in $files) {
  $text = Get-Content $f.FullName -Raw
  $matches = [regex]::Matches(
    $text,
    '@router\.(get|post|put|patch|delete)\(\s*["'']([^"'']*)["'']',
    'IgnoreCase')
  foreach ($m in $matches) {
    "{0}`t{1}`t{2}" -f $f.Name, $m.Groups[1].Value.ToUpper(), $m.Groups[2].Value
  }
}
(Select-String -Path "chaosgen\api\app.py" -Pattern "include_router\(").Count
```

Raw inventory (post–Stage 3 implement, 2026-09-13):

```text
audit.py	GET	/audit/recent
audit.py	GET	/audit/summary
catalog.py	GET	/catalog
catalog.py	POST	/catalog/{name}/queue
chat.py	POST	
chat.py	POST	/stream
chat.py	POST	/queue-action
control.py	POST	/halt
control.py	POST	/orphan-sweep
events.py	GET	/events/stream
experiments.py	GET	/experiments/history
experiments.py	POST	/experiments/run
health.py	GET	/health
pending.py	GET	/pending
pending.py	POST	/pending/{index}/approve
pending.py	POST	/pending/reject-all
pending.py	POST	/pending/{index}/reject
pending.py	DELETE	/pending/{index}
settings.py	GET	/settings
settings.py	PUT	/settings
status.py	GET	/status
telemetry.py	GET	/telemetry/ready
telemetry.py	POST	/telemetry/check
telemetry.py	POST	/telemetry/analyze
verdict.py	GET	/verdict/last
---
TOTAL_REGEX_BINDINGS=25
include_router=12
```

| Metric | After Stage 2b | After Stage 2c | After Stage 3 |
|--------|----------------|----------------|---------------|
| Canonical `@router.*` bindings | **25** | **25** (status payload only) | **25** |
| `include_router` mounts | **12** | **12** | **12** |
| New routes in Stage 3 | — | — | **0** (GET or mutating) |

**Numeric assert:** Stage 3 total == Stage 2c total == Stage 2b total (**25 / 12**). No new GET, no new POST/PUT/PATCH/DELETE.

Audit/verdict consumers remain GET-only (unchanged):

```text
audit.py	GET	/audit/recent
audit.py	GET	/audit/summary
verdict.py	GET	/verdict/last
```

UI reads only existing: `GET /v1/audit/recent`, `GET /v1/audit/summary`, `GET /v1/verdict/last`, `GET /v1/experiments/history`.

---

## Gate 3 — NarrativeVsFactsDiff join + unpaired honesty (+ mandatory test)

| Rule | Implementation |
|------|----------------|
| Join key | `joinKey="run_id"` only (`NarrativeVsFactsDiff.tsx`, AuditPage + EvaluationPage) |
| Pairing | AuditPage: history run by `run_id`, else `verdict/last` if same `run_id`; else `telemetryFacts=null` |
| Unpaired | Amber empty state: *“No matching telemetry / verdict”* — **no fabricated latency/error numbers** |
| Missing run_id | Explicit `unpairedReason` string; facts column empty |

Grep anchors:

```text
web/src/components/NarrativeVsFactsDiff.tsx:30:  joinKey: 'run_id';
web/src/components/NarrativeVsFactsDiff.tsx:108:          {unpaired ? (
web/src/components/NarrativeVsFactsDiff.tsx:111:                No matching telemetry / verdict
web/src/pages/AuditPage.tsx:394:              joinKey="run_id"
web/src/pages/EvaluationPage.tsx:104:            joinKey="run_id"
```

### Unpaired RTL test (mandatory Gate 3 evidence)

File: `web/src/components/NarrativeVsFactsDiff.test.tsx`

- Fixture A: `telemetryFacts={null}` → asserts string `No matching telemetry / verdict` present; asserts **absence** of `P99 Latency:`, `Error Rate:`, `Actual Duration:`, `Steady State Restored:`, `Verdict / SLI:`.
- Fixture B (control): paired facts → metric labels present; empty-state string absent.

Command:

```text
cd web && npm test
```

Raw:

```text
> vitest run
 Test Files  1 passed (1)
      Tests  2 passed (2)
EXIT: 0
```

---

## Gate 4 — Export respects active filters

`exportFiltered(filteredEvents, 'jsonl'|'csv')` receives the **already filtered** array (`filteredEvents`), not the full `events` list. Buttons label count as `Export JSONL ({filteredEvents.length})`.

```text
web/src/pages/AuditPage.tsx:34:function exportFiltered(events: AuditEvent[], format: 'jsonl' | 'csv') {
web/src/pages/AuditPage.tsx:209:            onClick={() => exportFiltered(filteredEvents, 'jsonl')}
web/src/pages/AuditPage.tsx:217:            onClick={() => exportFiltered(filteredEvents, 'csv')}
```

Filter axes feeding `filteredEvents`: infra hint · actor channel · path_used group · event_type.

---

## Web build + unit tests

Commands:

```text
cd web && npm test
cd web && npm run build
```

Raw (test):

```text
 Test Files  1 passed (1)
      Tests  2 passed (2)
EXIT: 0
```

Raw (build):

```text
> tsc && vite build
✓ 1649 modules transformed.
dist/assets/index-BQRqejxd.js   325.71 kB │ gzip: 92.69 kB
✓ built in 2.30s
EXIT: 0
```

---

## Grep anchors (Stage 3 surface)

```text
web/src/components/PeekPanel.tsx:29:export const PeekPanel: React.FC<PeekPanelProps>
web/src/lib/auditEnums.ts:6:export const PATH_USED_VALUES = [
web/src/pages/AuditPage.tsx:6:import { PeekPanel }
web/src/pages/AuditPage.tsx:34:function exportFiltered
web/src/pages/EvaluationPage.tsx:92:      <PeekPanel
```

---

## Coverage / index note

`check_index_coverage` on Stage 3 web paths: `freshness=not_tracked` / `audit.py=metadata_changed` — graph lag; claims above grounded in live `rg` + file dump, not graph alone.

---

## STOP

**Stage 3 COMPLETE for Operator/Claude review.**  
Do **not** start Stage 4 (Playwright honesty rehearsal) until authorized (`gogo 4`).
