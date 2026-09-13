# Route Inventory Evidence (Raw PowerShell — 2026-09-13)

## Method

```powershell
$files = Get-ChildItem -Path "chaosgen\api\routes" -Filter "*.py" |
  Where-Object { $_.Name -ne "__init__.py" }
foreach ($f in $files) {
  $text = Get-Content $f.FullName -Raw
  $matches = [regex]::Matches(
    $text,
    '@router\.(get|post|put|patch|delete)\(\s*["'']([^"'']+)["'']',
    'IgnoreCase')
  foreach ($m in $matches) {
    "{0}`t{1}`t{2}" -f $f.Name, $m.Groups[1].Value.ToUpper(), $m.Groups[2].Value
  }
}
```

## Raw output (verbatim)

```
audit.py	GET	/audit/recent
audit.py	GET	/audit/summary
catalog.py	GET	/catalog
catalog.py	POST	/catalog/{name}/queue
control.py	POST	/halt
control.py	POST	/orphan-sweep
control.py	POST	/control/orphan-sweep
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
```

## Counts (honest)

| Metric | Value |
|---|---|
| Total `@router.*` decorator bindings | **23** |
| Hidden alias (`include_in_schema=False`) | **1** — `POST /v1/control/orphan-sweep` |
| Distinct path strings including alias | **23** |
| Canonical bindings excluding hidden alias | **22** |
| Of which under prefix `/v1` (excl. `/health`) | **21** |

Routers registered in `chaosgen/api/app.py`: health, status, pending, control, audit, verdict, telemetry, catalog, experiments, settings, events (**11** `include_router` calls).

## Correction to prior plan claim

Earlier plan text claimed **"19 routes verified"**. That number is **not** reproducible from the raw inventory above. Correct wording going forward:

> **22 canonical HTTP bindings** (plus **1** hidden orphan-sweep alias) as of this evidence capture; routers mounted = 11.

Do not restate "19" without a new raw extraction that justifies the count.

---

## Stage 2b addendum (2026-09-13)

Added `chat.py` router. Fresh extraction excerpt:

```text
chat.py	POST	/stream
chat.py	POST	/queue-action
```

`POST /v1/chat` uses `@router.post("")` (empty path under prefix `/v1/chat`) — **not matched** by the non-empty-path regex above; verified by `tests/test_api_chat.py` and `app.include_router(chat.router)` at `chaosgen/api/app.py:100`.

Canonical total after Stage 2b: **25** HTTP bindings (22 prior + 3 chat). Routers mounted: **12**.
