"""Which chaos tools are installed where faults run, and which ChaosGen faults each enables (read-only)."""

from __future__ import annotations

from typing import Any, Callable, Optional, Sequence

from fastapi import APIRouter

from chaosgen.api.deps import GatewaySecretDep, OperatorDep, OrchestratorDep

router = APIRouter(prefix="/v1", tags=["tools"])

# Chaos Mesh kinds: the ChaosGen faults that use each one today, and what else the kind can do.
MESH_KINDS: dict[str, dict[str, Any]] = {
    "podchaos": {"faults": ["process_kill", "pod_failure", "container_kill"], "also": "nothing more"},
    "networkchaos": {"faults": ["network_latency", "packet_loss", "packet_corrupt", "packet_duplicate",
                                "bandwidth_limit", "network_partition"], "also": "nothing more"},
    "stresschaos": {"faults": ["resource_exhaustion"], "also": "nothing more (CPU and absolute memory are in)"},
    "iochaos": {"faults": [], "also": "disk latency and errors on a volume"},
    "timechaos": {"faults": [], "also": "clock skew (changes the target's clock)"},
    "dnschaos": {"faults": [], "also": "DNS errors (needs the Chaos DNS server)"},
    "httpchaos": {"faults": [], "also": "HTTP abort, delay and rewrite"},
    "kernelchaos": {"faults": [], "also": "kernel fault injection (node level)"},
    "jvmchaos": {"faults": [], "also": "JVM exceptions and latency"},
}


def _kind(crd: str) -> str:
    plural = crd.split(".", 1)[0]
    return plural[:-2] if plural.endswith("chaoses") else plural


def detect_tools(list_crds: Optional[Callable[[], Sequence[str]]],
                 controller: Optional[Callable[[], bool]]) -> dict[str, Any]:
    if list_crds is None:
        return {"reachable": False, "error": "Fault injection is not enabled or the cluster client is unavailable.",
                "chaos_mesh": None, "litmus": None}
    try:
        crds = sorted(str(name).lower() for name in list_crds())
    except Exception as exc:  # read-only probe; report, never raise
        return {"reachable": False, "error": f"Could not list CRDs: {type(exc).__name__}: {exc}",
                "chaos_mesh": None, "litmus": None}
    mesh = [c for c in crds if c.endswith(".chaos-mesh.org")]
    healthy = None
    if mesh and controller is not None:
        try:
            healthy = bool(controller())
        except Exception:
            healthy = None
    kinds = []
    for crd in mesh:
        kind = _kind(crd)
        if kind in MESH_KINDS:
            kinds.append({"kind": kind, "crd": crd, **MESH_KINDS[kind]})
    litmus = [c for c in crds if c.endswith(".litmuschaos.io")]
    return {
        "reachable": True, "error": None,
        "chaos_mesh": {"installed": bool(mesh), "controller_healthy": healthy, "kinds": kinds,
                       "faults": sorted({f for k in kinds for f in k["faults"]})},
        "litmus": {"installed": bool(litmus), "crds": litmus},
    }


@router.post("/tools/detect", summary="Detect chaos tools on the execution profile (read-only)")
def detect(orch: OrchestratorDep, operator: OperatorDep = None, _: GatewaySecretDep = None) -> dict[str, Any]:
    from chaosgen.config.infra_id import resolve_infra_id_from_settings
    from chaosgen.ucal.capability import default_controller_probe_from_settings, default_crd_lister_from_settings

    settings = orch._cg_settings
    found = detect_tools(default_crd_lister_from_settings(settings), default_controller_probe_from_settings(settings))
    modules = []
    for name in orch.list_modules():
        status = orch.get_module_status(name)
        modules.append({"name": name, "actions": orch.get_module_actions(name),
                        "status": status if isinstance(status, dict) else {"raw": status}})
    return {"profile": resolve_infra_id_from_settings(settings), **found, "modules": modules}
