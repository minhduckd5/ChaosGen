# Phase 2 Web SPA — Sealed Summary (2026-09-13)

Branch: `feat/api-layer-explore` (isolated from `main` SoR).  
Do **not** merge to `main` until post-defense Operator decision.

## Strategy gates (locked)

| Gate | Decision | Locked |
|------|----------|--------|
| **G1** | **B** — reuse/harden `web/` (not rewrite) | 2026-09-13 |
| **G2** | **A** — UX concurrency; backend serial FSM | 2026-09-13 |

## Stages completed

| Stage | Scope | Evidence |
|-------|--------|----------|
| **1** | AppShell, React Query, InfraContext, BoundedSSE, orphan-sweep canonical | [`stage1-verification-evidence.md`](./phase2/stage1-verification-evidence.md) |
| **2a** | HITL security, `api_halt`, ConfirmDialog, gateway secret (sessionStorage) | [`stage2a-verification-evidence.md`](./phase2/stage2a-verification-evidence.md) |
| **2b** | AI Chat Copilot, Zero Direct Execution, ActionCard → HITL only | [`stage2b-verification-evidence.md`](./phase2/stage2b-verification-evidence.md) |
| **2c** | Dashboard Overview, `active_run` on `GET /v1/status`, HALT clock clear | [`stage2c-verification-evidence.md`](./phase2/stage2c-verification-evidence.md) |
| **3** | PeekPanel, Audit 3-axis filters, NarrativeVsFactsDiff (`run_id`), unpaired RTL | [`stage3-verification-evidence.md`](./phase2/stage3-verification-evidence.md) |
| **4** | Playwright honesty: S1–S5 mock/UI + **S1b+S3b live** + S6 ZDE; retries=0 | [`stage4-verification-evidence.md`](./phase2/stage4-verification-evidence.md) |

Route inventory baseline after Stage 2b/3/4: **25** canonical bindings, **12** `include_router` mounts.

## Storage split (browser credentials) — intentional

| Credential | Store | Rationale |
|------------|--------|-----------|
| Operator name (`X-Operator-Name`) | **localStorage** | Survives tab close; convenience identity |
| Gateway secret (`X-Gateway-Secret`) | **sessionStorage** | Cleared when tab closes; higher sensitivity |

Early Stage 2a draft text that said operator→sessionStorage is **superseded by implementation** in `web/src/lib/api.ts`. Gateway secret was **not** moved to localStorage.

## S5 honesty caveat

Stage 4 S5 asserts **browser operator identity** persistence (localStorage) after “Save Browser Credentials” + reload.  
It does **not** alone prove server `PUT`/`GET /v1/settings` round-trip (that is the separate “Save Configuration” path). Documented in Stage 4 evidence.

## Post-seal posture

- Feature expansion on this branch: **stopped** pending Operator (thesis vs more work).
- Remote backup: push `feat/api-layer-explore` only — **no PR to main** unless Operator requests.
- Thesis writing may cite this file + per-stage evidence packs.
