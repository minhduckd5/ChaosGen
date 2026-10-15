# Static synthetic Advisor — implementation, browser acceptance pending

Update2026-10-15: a browser-tool initial render was observed, but screenshot
dimensions disagreed with reported viewport/computed layout; these are limited
render observations, not verified keyboard/download/storage acceptance. The
official Codex In-app Browser again denied `file:` via its URL policy and
explicitly prohibited workarounds/alternate surfaces. Browser acceptance stays
BLOCKED. Current attempt receipt and owner checklist are in
`lab-domain-projector-readiness-20261015.md`; no HTML/source change was made.

Open `web/demo-offline/advisor.html` locally with a human-controlled browser.
The page is a self-contained file with inline CSS/JavaScript and no dependency,
font, asset, server, provider or production API requirement. There is no route
integration into the regular application. It imports no production ActionCard,
queue, compiler or injection client. The display is a prewritten synthetic
scenario, not a model/LLM result or evidence of compiler readiness.

Design direction is an industrial editorial console: paper/ink/rust colors
adapt the existing theme, Georgia display typography and Consolas metadata
use local fonts, and an asymmetric hypothesis/context layout emphasizes scope.
DFII is 13 (impact 4, context 4, feasibility 4, performance 5, consistency risk
4). This is a qualitative
design judgment, not measured usability. Focus outlines, responsive stacking,
semantic tables and live status text are implemented. Actual desktop/mobile
layout, accessibility tree and keyboard behavior remain browser checks.

Every card, queue row and exported audit DTO retains exactly
`demo, gatekeeper bypassed`, `origin=synthetic_fixture` and
`execution_authorized=false`. `SANDBOX_READY` is fixture display data only.
Enqueue and approve/reject are simulated local state transitions. Enqueue and
repeated identical decisions are idempotent; a conflicting final decision is
denied. Queue cardinality is one and audit cardinality at most two. State
disappears on reload. Export saves fabricated local DTOs only. There is no
Arm/inject action, backend queue mutation, credential discovery, local storage,
telemetry connection or inference. The template's frontend target is explicitly
separate from the selected recommendationservice A1 target.

The retry addendum does not operate in this page: no provider request can be
made. Future inference requires separate approved implementation/runtime
rights, a pinned final retry policy, disabled SDK/transport retries and a single
bounded call; it cannot be inferred from these UI tests.

Run the existing local Node runtime against the source and fabricated DOM:

```powershell
& 'D:/nodejs/node.exe' tests/test_lab_domain_static_ui.cjs
```

The harness uses Node built-ins only. It checks detached snapshots, idempotent
enqueue/decisions, denied ID/action changes, label preservation after JSON
serialization, visible text rendering in a minimal synthetic DOM and zero
network dispatches. It statically verifies CSP `connect-src 'none'`, absence of
external resources and no network/storage/HTML injection primitives. It is not
a real browser and does not prove visual, download or keyboard acceptance.

Browser Use rejected local `file:` navigation because only HTTP/HTTPS are
allowed. No alternate surface, server, indirect route or browser-policy bypass
was attempted. Browser acceptance is **BLOCKED**, and the immutable replay
viewer has not been started because the approved workflow stops at blockers.
Code/test hashes and the blocker are in `lab-domain-advisor-verification.json`.

Resilience hypothesis: repeated or invalid simulated decisions neither create
duplicate queue entries nor dispatch operations; a disconnected page remains
usable with fabricated data. These properties passed local synthetic checks.
Blast radius is the isolated HTML file and in-memory DTOs. Fast local rollback
is closing the page or reverting its local commit while retaining verification
artifacts. No live recovery or under-60-second Z cleanup proof is established.
