# Stage 1 Verification Evidence (Raw — 2026-09-13)

Responds to Claude double-check items. Numbers below are from live shell runs on `feat/api-layer-explore` @ working tree after Stage 1.

---

## 1. Coverage floor 70% (P0 CI)

### Config (`pytest.ini`)

```
addopts = --cov=chaosgen --cov-report=term-missing --cov-fail-under=70
```

### 1a. Sidecar-only **with** coverage (source of the “28%” figure)

Command:

```text
python -m pytest tests/test_api_sidecar.py -q --tb=no
```

Raw tail:

```text
TOTAL                                           11378   8176    28%
FAIL Required test coverage of 70% not reached. Total coverage: 28.14%
30 passed, 6 warnings in 31.21s
EXIT: 1
```

**Interpretation:** 30 tests **passed**. Exit 1 is **only** because file-scoped run measures coverage across all of `chaosgen/` and gets ~28%. This is **not** a Stage 1 regression. Prior Stage 1 report used `--no-cov` for green EXIT; the 28% number came from an earlier **with-cov** sidecar run (same pattern as this capture).

### 1b. Full suite **with** coverage (CI floor)

Command:

```text
python -m pytest tests/ -q --tb=no
```

Raw tail:

```text
TOTAL                                           13229   3602    73%
Required test coverage of 70% reached. Total coverage: 72.77%
729 passed, 2 skipped, 24 warnings in 258.48s (0:04:18)
EXIT: 0
```

**Floor 70% still met after Stage 1 route change.**

---

## 2. Raw `control.py` orphan-sweep (grep + full file)

### Grep

```text
Select-String chaosgen\api\routes\control.py -Pattern orphan-sweep
35:    "/orphan-sweep",

Select-String control.py, api.ts, test_api_sidecar.py -Pattern control/orphan-sweep
(zero matches)
```

### Full `chaosgen/api/routes/control.py` (63 lines)

Only one orphan decorator remains: `@router.post("/orphan-sweep", ...)`. Hidden alias `@router.post("/control/orphan-sweep", include_in_schema=False)` **removed**.

Client/tests:

```text
api.ts:106: `/v1/orphan-sweep?older_than_seconds=...`
test_api_sidecar.py:86:  "/v1/orphan-sweep"
test_api_sidecar.py:439: "/v1/orphan-sweep?older_than_seconds=0"
```

---

## 3. Test count 707 → 729 (+2 skip)

### Collect-only (raw)

| Ref | Command | Result |
|---|---|---|
| `main` (worktree) | `pytest tests/ --collect-only -q --no-cov` | **693 tests collected** |
| `feat/api-layer-explore` (HEAD+Stage1 WT) | same | **731 tests collected** |
| Run outcome | `pytest tests/` with cov | **729 passed, 2 skipped** (= 731 collected) |

### Honest accounting

- Plan text “707” was an **older approximate/snapshot** in docs — **not** equal to current `main` collect (693) nor current branch (731).
- `git diff --name-status main...HEAD -- tests/`:
  - `A tests/test_api_sidecar.py` (Phase 1 — **30** tests)
  - `M tests/test_audit_hooks.py`
  - `M tests/test_orchestrator_hitl.py`
- **Stage 1 did not add/remove test functions.** It only rewrote two string paths inside existing `test_api_sidecar.py`.
- Delta **731 − 693 = 38** collected items vs `main` is almost entirely **Phase 1 branch growth** (API sidecar suite + HITL/audit test edits), not Stage 1 inventing replacements to hide deletions.

---

## 4. Package versions (npm ls + lock)

```text
npm ls @tanstack/react-query react-router-dom --depth=0

chaosgen-web@0.2.0 H:\Project\AIO-Chaos-Tool\web
+-- @tanstack/react-query@5.102.8
`-- react-router-dom@6.30.6

package.json:
  "@tanstack/react-query": "^5.62.0"
  "react-router-dom": "^6.28.0"

package-lock.json resolved (node -e):
  @tanstack/react-query 5.102.8
  react-router-dom 6.30.6
```

---

## Stage 1 scope checklist (unchanged)

1. Canonical orphan-sweep — verified §2  
2. Packages — verified §4  
3. AppShell + QueryErrorBoundary — present under `web/src/components/`  
4. Infra Context Switcher — `InfraContext.tsx` + TopBar select  
5. BoundedSSEClient — `sseClient.ts` wired in `useEventStream.ts`  

**Build:** `npm run build` EXIT 0 (after TS unused-import fix).

**Stop:** Still awaiting Operator authorize for Stage 2a.
