# Stage 2c Verification Evidence (Raw — 2026-09-13)

Stage 2c = Dashboard Overview Tab (+ `active_run` on `GET /v1/status`).  
**Stage 3 NOT started.**

Branch: `feat/api-layer-explore` after Stage 2c.

---

## Scope delivered

| Item | Evidence |
|------|----------|
| `DashboardPage` at `/` and `/dashboard` | `web/src/App.tsx:19–20` |
| Sidebar **Dashboard** first | `web/src/components/Sidebar.tsx` + `LayoutDashboard` |
| FSM strip + Prom/Loki ready + pending + recent runs + HALT | `web/src/pages/DashboardPage.tsx` |
| Active run detail when injecting/verifying/rollback/steady_state_check | same page + `status.active_run` |
| `GET /v1/status` enriched | `chaosgen/api/routes/status.py` |
| Run clock | set on new `_run_id`; **cleared on HALT + idle cleanup** (post Claude review) |
| No `discovery/map` | unchanged OUT OF SCOPE |

---

## 1. Status API — active_run

Command:

```text
python -m pytest tests/test_api_sidecar.py::TestApiHealthAndAuth -q --tb=short --no-cov
```

Raw:

```text
5 passed, 1 warning in 9.02s
```

Includes `test_status_idle_has_null_active_run` and `test_status_active_run_metadata` (target, fault_types, elapsed_seconds).

---

## 2. Full suite + coverage

Command:

```text
python -m pytest tests/ -q --tb=no
```

Raw tail (from terminal capture):

```text
TOTAL                                           13434   3639    73%
Required test coverage of 70% reached. Total coverage: 72.91%
738 passed, 2 skipped, 39 warnings in 274.28s (0:04:34)
EXIT: 0
```

(Stage 2b was 736 passed / 72.86%; Stage 2c adds 2 status tests → 738.)

---

## 3. Web build

```text
cd web && npm run build
✓ 1646 modules transformed.
dist/assets/index-DH0XfSUZ.js   316.60 kB │ gzip: 89.72 kB
✓ built in 15.06s
EXIT: 0
```

---

## 4. Grep anchors

```text
chaosgen/api/routes/status.py:64:        "active_run": _active_run_payload(orch),
web/src/App.tsx:19:            <Route index element={<DashboardPage />} />
web/src/App.tsx:20:            <Route path="dashboard" element={<DashboardPage />} />
web/src/components/Sidebar.tsx:41:                <LayoutDashboard ... />
web/src/pages/DashboardPage.tsx:31:export const DashboardPage
```

---

## Addendum — Claude active_run double-check (same day)

### 1. Full `_active_run_payload` (verbatim)

```python
_ACTIVE_RUN_STATES = frozenset(
    {"injecting", "verifying", "rollback", "steady_state_check"}
)

def _active_run_payload(orch) -> Optional[dict[str, Any]]:
    if orch.state not in _ACTIVE_RUN_STATES:
        return None
    exp = getattr(orch, "current_experiment", None)
    if exp is None:
        return {
            "run_id": getattr(orch, "_run_id", None),
            "name": None,
            "target": None,
            "namespace": None,
            "fault_types": [],
            "elapsed_seconds": None,
        }
    target = getattr(exp, "target", None)
    faults = []
    for fault in getattr(exp, "faults", None) or []:
        ft = getattr(fault, "fault_type", None)
        faults.append(ft.value if hasattr(ft, "value") else str(ft))
    started = getattr(orch, "_active_run_started_at", None)
    elapsed = None
    if isinstance(started, (int, float)):
        elapsed = max(0, int(time.time() - started))
    return {
        "run_id": getattr(orch, "_run_id", None),
        "name": getattr(exp, "name", None),
        "target": getattr(target, "name", None) if target else None,
        "namespace": getattr(target, "namespace", None) if target else None,
        "fault_types": faults,
        "elapsed_seconds": elapsed,
    }
```

**Idle safety:** first line — if `state ∉ _ACTIVE_RUN_STATES` (includes `idle`, `pending_approval`) → **`None`**. Stale `_active_run_started_at` / `current_experiment` cannot appear in the JSON while idle.

Field sources: `orch.current_experiment.target.{name,namespace}`, `fault.fault_type`, `orch._run_id`, elapsed = `now - orch._active_run_started_at`.

### 2. Clock clear on HALT / idle (fix after review)

**Prior gap (honest):** first Stage 2c cut only *set* `_active_run_started_at` on new `_run_id`; HALT did **not** clear it. Idle API was still safe via state gate, but post-HALT `rollback` could keep ticking elapsed.

**Fix applied:**
- `halt_active_experiment`: `self._active_run_started_at = None` immediately
- `_cleanup_and_requeue_pending` / `_requeue_pending_after_run` / `_clear_pending`: also clear

After HALT while still in `rollback`: `active_run` may still show target/faults (operator needs that) but **`elapsed_seconds` is `None`** (clock cleared). When `state=idle`: `active_run is None`.

### 3. Raw idle / HALT assertions

```python
def test_status_idle_has_null_active_run(self, client: TestClient):
    resp = client.get("/v1/status")
    assert resp.status_code == 200
    data = resp.json()
    assert data["state"] == "idle"
    assert data.get("active_run") is None
    assert data.get("pending_count") == 0

def test_status_active_run_cleared_when_returning_to_idle(...):
    # ... set injecting + elapsed >= 40 ...
    orch.halt_active_experiment()
    assert orch._active_run_started_at is None
    # rollback may still expose active_run but elapsed_seconds is None
    orch.state = "idle"
    idle = client.get("/v1/status").json()
    assert idle["state"] == "idle"
    assert idle["active_run"] is None
```

Re-run:

```text
python -m pytest tests/test_api_sidecar.py::TestApiHealthAndAuth -q --tb=short --no-cov
6 passed, 6 warnings in 7.44s
```

**Extra CI (Claude backlog closed same day):** `test_status_rollback_keeps_target_clears_elapsed` — asserts `rollback` keeps `target`/`fault_types` and `elapsed_seconds is None`. Raw: **2 passed** (idle + rollback pair).

---

## STOP GATE

- Stage 2c active_run evidence tightened (+ HALT clock clear fix + rollback regression test).
- **Do not start Stage 3** until Operator re-authorizes (`gogo 3`).
