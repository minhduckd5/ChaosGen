# Isolated synthetic UI demo

Opt in explicitly, from `web`, in PowerShell:

```powershell
$env:VITE_CHAOSGEN_SYNTHETIC_DEMO='1'
npm run dev -- --host 127.0.0.1
```

Open Analyze (`/telemetry`). Load a labelled success/refusal/error example, confirm synthetic provenance, then Analyze. Refusal can explicitly fall back to the simulated current model. Export contains synthetic source wording. This is a UI simulation: no inference, training, approved real bundle, real model decision or resilience result is claimed.

The immutable fixture registry is `src/demo/syntheticDemo.ts`, schema `chaosgen-synthetic-ui-registry/1`. It never reads/writes `models/adaptive-registry.json`, model artifacts, saved configuration or lab files. With the flag enabled, the API helper uses in-memory responses; unsupported operations fail closed and SSE stays disconnected. Staged examples are permanently blocked from approval/execution. No HALT qualification is implied.

Demo order: **capture first**, then manually stage the synthetic Catalog scenario, then review pending approval/readiness. Pending entries block capture with HTTP 409, matching the real endpoint. Capture does not generate the library scenario. Reload clears the in-memory queue. Never use web Approve & run against a real target; use only the separately qualified command-line workflow under its own authorization.

Disable with `Remove-Item Env:VITE_CHAOSGEN_SYNTHETIC_DEMO` and restart Vite (or rebuild). The flag is build-time: a demo build remains a demo until rebuilt without it. Do not publish a demo build as the live application. Thesis/advisor claims remain refusal behavior and tested selection logic; these UI fixtures are not evidence of a real model choice or an end-to-end fault run.

The adapter's fixture choice is not additional validation of the backend selection algorithm. Keep any selection-logic claim tied to its separate backend tests.
