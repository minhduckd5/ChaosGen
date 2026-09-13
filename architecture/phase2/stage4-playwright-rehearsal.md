# Stage 4 Detailed Technical Specification: Browser Honesty Rehearsal Verification

## 1. Context & Blast Radius Analysis
- **Domain Scope:** Automated Testing, End-to-End Resilience Verification, SRE Honesty Guarantee.
- **Target Files:**
  - `web/playwright.config.ts` (honesty project `retries: 0`)
  - `web/e2e/honesty.spec.ts` (S1–S5 + S1b + S3b live + S6 ZDE)
  - Minimal UI hooks only (`data-testid`, SSE status, offline/online) — no FSM semantics change
- **Blast Radius:** Testing + testability hooks; zero orchestrator behavior change.

---

## 2. Locked preflight (Claude 2026-09-13)

| Gate | Lock |
|------|------|
| Mock vs live | S1–S3 mock UI **and** **both** S1b (FSM 409) + S3b (blast 422) live |
| Detail strings | Real API: `"not idle"`, `"Blast radius validation failed"` — never draft fabrications |
| Gateway | E2E runs with `CHAOSGEN_GATEWAY_SECRET` **UNSET** |
| ZDE | Scenario 6 IN SCOPE (browser ActionCard surface) |
| Retries | Honesty project **`retries: 0`**; evidence first-attempt matrix required |

---

## 3. Scenario matrix

| ID | Mode | Assert |
|----|------|--------|
| S1 | mock `POST /v1/experiments/run` 409 | `error-banner` contains `not idle` |
| S2 | mock approve 409 | conflict banner / `already been resolved` |
| S3 | mock run 422 | `blast-radius-alert` contains `Blast radius validation failed` |
| **S1b** | **live** queue catalog → pending_approval → hatch | UI + API probe 409 `not idle` |
| **S3b** | **live** hatch `kube-system` | UI + API probe 422 blast string |
| S4 | setOffline / online | LIVE → RECONNECTING → LIVE |
| S5 | Settings operator localStorage | value persists across reload |
| S6 | mock `POST /v1/chat` | ActionCard: Queue to HITL only; no Execute/Approve |

---

## 4. Commands

```text
cd web && npm run build && npx playwright test --project=honesty
```

Evidence: [`stage4-verification-evidence.md`](./stage4-verification-evidence.md)

---

## STOP

**IMPLEMENTED 2026-09-13** (`gogo 4`). Await Operator/Claude review. Phase 2 seal — no further feature stages without new authorization.
