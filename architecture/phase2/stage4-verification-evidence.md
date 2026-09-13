# Stage 4 Verification Evidence (Raw — 2026-09-13)

Stage 4 = Browser Honesty Rehearsal (S1–S5 + **S1b + S3b live** + S6 ZDE).  
**Phase 2 web SPA parity on this branch is sealed pending Operator/Claude review.**

Branch: `feat/api-layer-explore` after Stage 4.  
Skills: `webapp-testing`, locked Stage 4 preflight plan.

---

## Scope delivered

| Item | Evidence |
|------|----------|
| Mock S1–S3 (409/422 UI) | `web/e2e/honesty.spec.ts` |
| **S1b live** FSM 409 + API probe | same — `not idle` |
| **S3b live** blast 422 + API probe | same — `Blast radius validation failed` |
| S4 SSE LIVE→RECONNECTING→LIVE | `useEventStream` offline/online + TopBar `data-testid=sse-status-indicator` |
| S5 settings operator persistence | localStorage via Settings |
| S6 ZDE browser | ActionCard Queue-only, no Execute/Approve |
| Honesty project `retries: 0` | `web/playwright.config.ts` project `honesty` |

---

## Gateway

```text
CHAOSGEN_GATEWAY_SECRET = UNSET (webServer env forces '')
```

Mutating calls use `X-Operator-Name` only (matches Stage 2a when secret unset).

---

## Contract honesty (no fabricated detail strings)

| Case | Status | Substring asserted |
|------|--------|--------------------|
| Mock/live 409 | 409 | `not idle` |
| Mock/live 422 | 422 | `Blast radius validation failed` |

Draft strings (`MachineError: ... verifying`, `Target affects 45%`) **rejected** — not used.

---

## First-attempt matrix (retries=0)

Command:

```text
cd web && npm run build && npx playwright test --project=honesty
```

Raw (verbatim):

```text
Running 8 tests using 1 worker
  ok 1 S1 mock: FSM 409 UI surfaces real-shaped detail (696ms)
  ok 2 S2 mock: concurrent approval race 409 (684ms)
  ok 3 S3 mock: blast radius 422 UI (670ms)
  ok 4 S1b live: real FSM 409 when pending_approval (not idle) (1.2s)
  ok 5 S3b live: real blast-radius 422 for kube-system (1.1s)
  ok 6 S4: SSE reconnect LIVE → RECONNECTING → LIVE (656ms)
  ok 7 S5: settings operator persistence (localStorage) (652ms)
  ok 8 S6 ZDE: ActionCard has Queue to HITL only (no Execute/Approve) (677ms)

  8 passed (7.1s)
EXIT: 0
```

| Scenario | First attempt | Retries used |
|----------|---------------|--------------|
| S1 mock | PASS | 0 |
| S2 mock | PASS | 0 |
| S3 mock | PASS | 0 |
| **S1b live** | PASS | 0 |
| **S3b live** | PASS | 0 |
| S4 SSE | PASS | 0 |
| S5 settings | PASS | 0 |
| S6 ZDE | PASS | 0 |

**Note:** An earlier run (before `window` offline/online hooks) failed S4 once on first attempt; after the minimal hook, the suite above is clean first-attempt green. No retries configured on honesty project.

---

## Minimal UI hooks (testability only)

| Hook | File |
|------|------|
| `data-testid=error-banner` / `blast-radius-alert` | ExperimentsPage, TelemetryAdvisorPage |
| `data-testid=sse-status-indicator` + LIVE/RECONNECTING | TopBar + useEventStream |
| offline/online → RECONNECTING | useEventStream |
| `data-testid=action-card` / `queue-to-hitl` / `ai-chat-drawer` | ActionCard, AIChatDrawer |

No FSM/orchestrator semantics changed.

---

## Unit regression (Stage 3 Gate 3)

```text
cd web && npm test
 Test Files  1 passed (1)
      Tests  2 passed (2)
```

---

## Clarifications (Claude review — storage + S5)

### Operator name: localStorage (intentional); gateway secret: still sessionStorage

Implementation in `web/src/lib/api.ts`:

| Key | Store | Intentional? |
|-----|--------|--------------|
| `chaosgen_operator_name` | **localStorage** | Yes — durable operator identity across tabs/sessions |
| `chaosgen_gateway_secret` | **sessionStorage** | Yes — secret dies with tab; **not** moved to localStorage |

Early Stage 2a draft prose that mentioned operator→sessionStorage is superseded. Gateway secret remains the safer session-scoped store.

### S5 does NOT prove server settings round-trip

S5 clicks **Save Browser Credentials** (localStorage/sessionStorage only), then reload, then reads the operator input.  
That proves **browser identity persistence**, not `PUT`/`GET /v1/settings`.

Server settings use a separate control: **Save Configuration** → `api.updateSettings` → invalidate → `GET /v1/settings` into `formSettings`. S5 as shipped does not assert that path. If a later honesty addendum is needed, add **S5b**: mutate a server setting → PUT → reload → assert value from network `GET /v1/settings` (not only localStorage).

---

## STOP

**Stage 4 COMPLETE for Operator/Claude review.**  
Phase 2 planned stages (1→2a→2b→2c→3→4) are implementation-complete on this branch.  
Do **not** open new feature stages without a new Operator authorization. Thesis vs further expansion is an Operator decision.

See also: [`architecture/phase2-sealed.md`](../phase2-sealed.md).
