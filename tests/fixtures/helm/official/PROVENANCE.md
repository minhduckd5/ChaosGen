# Chaos Mesh Helm chart artifact — provenance (PR3 chart contract)

| Field | Value |
|---|---|
| Chart name | `chaos-mesh` |
| Chart / app version | `2.6.3` |
| Artifact file | `chaos-mesh-2.6.3.tgz` (vendored next to this file) |
| SHA256 | `64815AFB5BE7E36AB1A9689C9F0762C3E6934C784D5179107FCF7ECFFF0EF545` |
| Upstream | Helm repo `https://charts.chaos-mesh.org` chart `chaos-mesh/chaos-mesh` |
| Acquisition | `helm pull chaos-mesh/chaos-mesh --version 2.6.3` (local; no cluster required) |
| Label values key | **`customLabels`** (see `values.yaml` + `templates/_helpers.tpl` → `chaos-mesh.labels`) |
| Not supported | `commonLabels` — **absent** from Chaos Mesh 2.6.3 chart values |

## Ownership contract under test

Adapter passes session ownership via Helm values:

```yaml
customLabels:
  chaosgen.io/owned-by: aio
  chaosgen.io/lab-session: <session_id>
```

Inventory-relevant rendered objects (must carry those labels):

- `Deployment` / `chaos-controller-manager` (controller health / ownership scan)
- `DaemonSet` / `chaos-daemon` (node agent)

## Non-proof

The sibling tree `tests/fixtures/helm/chaos-mesh-label-fixture/` is a **self-built** chart used only for offline YAML shape checks. It is **not** evidence that the pinned upstream chart honors label keys.
