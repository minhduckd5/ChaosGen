# Stage 2a Verification Evidence (Raw — 2026-09-13)

Stage 2a = HITL + security only. **Stage 2b (AI Chat Copilot) NOT started.**

Branch: `feat/api-layer-explore` working tree after Stage 2a.

**Addendum (same day):** Claude review asked for per-route gateway wiring + raw grep + explicit `target_scope` honesty. Sections **4–6** below replace the prior prose-only “Grep anchors”.

---

## Scope delivered

| Item | Evidence |
|------|----------|
| `path_used="api_halt"` on `POST /v1/halt` | `chaosgen/api/routes/control.py:42–48`; `PathUsed` includes `api_halt` in `chaosgen/storage/audit.py` |
| `target_scope` | **Metadata only** — see §6 (does **not** change halt behavior) |
| Optional `CHAOSGEN_GATEWAY_SECRET` / `X-Gateway-Secret` | Per-route table §5 + raw grep §4 |
| Gateway secret in `sessionStorage` | `web/src/lib/api.ts` |
| Settings UI for browser credentials | `web/src/pages/SettingsPage.tsx` section 0 |
| `ConfirmDialog` (primary/danger) | `web/src/components/ConfirmDialog.tsx` |
| HALT / Reject-All / Sweep confirmations | ExperimentsPage, TelemetryAdvisorPage, SettingsPage |
| Approve arm modal | Existing TelemetryAdvisor two-step arm checkbox |

---

## 1. Sidecar tests (no cov)

Command:

```text
python -m pytest tests/test_api_sidecar.py -q --tb=line --no-cov
```

Raw:

```text
33 passed, 21 warnings in 18.66s
```

New assertions: halt returns `path_used=api_halt`; `target_scope` query; gateway optional/required when env set.

---

## 2. Full suite **with** coverage (CI floor)

Command:

```text
python -m pytest tests/ -q --tb=no
```

Raw tail:

```text
TOTAL                                           13241   3601    73%
Required test coverage of 70% reached. Total coverage: 72.80%
732 passed, 2 skipped, 39 warnings in 279.26s (0:04:39)
EXIT: 0
```

(Stage 1 was 729 passed / 72.77%; Stage 2a adds 3 sidecar tests → 732.)

---

## 3. Web build

Command:

```text
cd web && npm run build
```

Raw:

```text
> tsc && vite build
✓ 1643 modules transformed.
dist/assets/index-BzGg7FMi.js   300.46 kB │ gzip: 86.60 kB
✓ built in 3.11s
EXIT: 0
```

---

## 4. Raw grep — `GatewaySecretDep` / `require_gateway_secret`

Command:

```text
rg -n "GatewaySecretDep|require_gateway_secret" chaosgen/api/routes chaosgen/api/deps.py
```

Raw output (captured 2026-09-13):

```text
chaosgen/api/deps.py:44:def require_gateway_secret_if_configured(
chaosgen/api/deps.py:64:GatewaySecretDep = Annotated[None, Depends(require_gateway_secret_if_configured)]
chaosgen/api/deps.py:98:    _: GatewaySecretDep,
chaosgen/api/routes\telemetry.py:10:from chaosgen.api.deps import GatewaySecretDep, MutatingLockDep, OperatorDep, OrchestratorDep
chaosgen/api/routes\telemetry.py:107:    _: GatewaySecretDep = None,
chaosgen/api/routes\settings.py:10:from chaosgen.api.deps import GatewaySecretDep, MutatingLockDep, OperatorDep, OrchestratorDep
chaosgen/api/routes\settings.py:61:    _: GatewaySecretDep = None,
chaosgen/api/routes\control.py:10:    GatewaySecretDep,
chaosgen/api/routes\control.py:34:    _: GatewaySecretDep,
chaosgen/api/routes\control.py:62:    _: GatewaySecretDep = None,
chaosgen/api/routes\pending.py:9:from chaosgen.api.deps import GatewaySecretDep, MutatingLockDep, OperatorDep, OrchestratorDep
chaosgen/api/routes\pending.py:81:    _: GatewaySecretDep,
chaosgen/api/routes\pending.py:100:    _: GatewaySecretDep,
chaosgen/api/routes\pending.py:120:    _: GatewaySecretDep,
chaosgen/api/routes\catalog.py:11:from chaosgen.api.deps import GatewaySecretDep, MutatingLockDep, OperatorDep, OrchestratorDep
chaosgen/api/routes\catalog.py:65:    _: GatewaySecretDep = None,
chaosgen/api/routes\experiments.py:9:from chaosgen.api.deps import GatewaySecretDep, MutatingLockDep, OperatorDep, OrchestratorDep
chaosgen/api/routes\experiments.py:49:    _: GatewaySecretDep = None,
```

**Count:** **9** FastAPI handler parameter injections of `GatewaySecretDep` under `chaosgen/api/routes/` (import lines excluded). `deps.py:98` is `get_mutating_context` helper — not a public HTTP route.

---

## 5. Per-route gateway wiring (not filename-grouped)

| HTTP route | Handler | `GatewaySecretDep` line |
|------------|---------|-------------------------|
| `POST /v1/halt` | `halt` | `control.py:34` |
| `POST /v1/orphan-sweep` | `orphan_sweep` | `control.py:62` |
| `POST /v1/pending/{index}/approve` | `approve_pending` | `pending.py:81` |
| `POST /v1/pending/reject-all` | `reject_all_pending` | `pending.py:100` |
| `POST /v1/pending/{index}/reject` | `reject_single_pending` | `pending.py:120` |
| `DELETE /v1/pending/{index}` | **same** `reject_single_pending` (dual decorator) | `pending.py:120` |
| `POST /v1/experiments/run` | `run_direct_experiment` | `experiments.py:49` |
| `POST /v1/catalog/{name}/queue` | `queue_catalog_scenario` | `catalog.py:65` |
| `POST /v1/telemetry/analyze` | `telemetry_analyze` | `telemetry.py:107` |
| `PUT /v1/settings` | `update_settings` | `settings.py:61` |

**Pending detail:** all **four** mutating pending HTTP methods are covered. `POST …/reject` and `DELETE …/{index}` share one handler; that handler has `GatewaySecretDep` once at `pending.py:120`, so both methods enforce the secret.

**Not wired (intentional — non-mutating / no operator):** e.g. `GET /v1/pending`, `POST /v1/telemetry/check` (probe only, no `OperatorDep`).

---

## 6. `target_scope` honesty (G2=A)

**One-line claim:** `POST /v1/halt?target_scope=…` still calls `orch.halt_active_experiment()` with **no scope argument** and **always aborts the single global active run**; `target_scope` is only normalized and returned in the JSON body for operator intent / future use — it does **not** change halt behavior.

Supporting lines:

```text
# control.py — scope never passed into halt
43:        outcome = orch.halt_active_experiment()
44:        scope = (target_scope or "global").strip() or "global"
48:            "target_scope": scope,

# orchestrator.py — signature has no target_scope
589:    def halt_active_experiment(self) -> Dict[str, Any]:
```

Docstring on the route already states: *"target_scope is recorded for operator intent; FSM remains single-active-run (G2=A)."*

---

## STOP GATE

- Stage 2a evidence tightened for Claude double-check; **still no Stage 2b** until Operator re-authorizes.
