"""K8s inject capability probe — adapter / dependency / RBAC / target (Lab Mesh PR2)."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Literal, Optional, Sequence

from chaosgen.advisor.chaos_eligibility import is_non_injectable_service
from chaosgen.schemas.faults import FaultType

logger = logging.getLogger(__name__)

ReadinessState = Literal[
    "ready",
    "requires_setup",
    "missing_adapter",
    "insufficient_permissions",
]

# Faults with a K8s translate + ChaosMesh/delete_pod path today.
# --- START MODIFICATION ---
# PR5: RESOURCE_EXHAUSTION → StressChaos adapter (offline emit + capability).
_K8S_ADAPTER_SUPPORTED: frozenset[FaultType] = frozenset(
    {
        FaultType.NETWORK_LATENCY,
        FaultType.PACKET_LOSS,
        FaultType.PROCESS_KILL,
        FaultType.SERVICE_FAILURE,
        FaultType.NODE_FAILURE,
        FaultType.RESOURCE_EXHAUSTION,
        FaultType.POD_FAILURE,
        FaultType.PACKET_CORRUPT,
        FaultType.PACKET_DUPLICATE,
        FaultType.BANDWIDTH_LIMIT,
        FaultType.NETWORK_PARTITION,
        FaultType.CONTAINER_KILL,
    }
)
# --- END MODIFICATION ---

# Require Chaos Mesh CRDs (not satisfied by delete_pod alone).
_MESH_REQUIRED: frozenset[FaultType] = frozenset(
    {
        FaultType.NETWORK_LATENCY,
        FaultType.PACKET_LOSS,
        FaultType.RESOURCE_EXHAUSTION,
        FaultType.POD_FAILURE,  # delete_pod cannot keep a pod failed
        FaultType.PACKET_CORRUPT,
        FaultType.PACKET_DUPLICATE,
        FaultType.BANDWIDTH_LIMIT,
        FaultType.NETWORK_PARTITION,
        FaultType.CONTAINER_KILL,  # delete_pod would kill the whole pod
    }
)


@dataclass
class CapabilityReport:
    fault_type: FaultType
    state: ReadinessState
    reasons: list[str] = field(default_factory=list)
    mesh_crds_present: Optional[bool] = None
    controller_healthy: Optional[bool] = None
    run_rbac_ok: Optional[bool] = None
    target_ok: Optional[bool] = None
    can_prepare: Optional[bool] = None
    can_run: Optional[bool] = None

    @property
    def arm_allowed(self) -> bool:
        return self.state == "ready"


@dataclass
class DependencyHealth:
    """Mesh dependency health beyond CRD presence."""

    controller_healthy: Optional[bool] = None
    error: Optional[str] = None


@dataclass
class RunRbacProbe:
    """Run-rights: create/delete/get Mesh CRs + list pods for selectors."""

    ok: Optional[bool] = None
    error: Optional[str] = None


def adapter_supports_k8s(fault_type: FaultType) -> bool:
    return fault_type in _K8S_ADAPTER_SUPPORTED


def mesh_required(fault_type: FaultType) -> bool:
    return fault_type in _MESH_REQUIRED


def probe_mesh_crds(
    *,
    list_crds: Optional[Callable[[], Sequence[str]]] = None,
) -> tuple[Optional[bool], Optional[str]]:
    """
    Returns (present, error).
    present True if any Chaos Mesh CRD useful for prepare detection is listed
    (NetworkChaos / PodChaos / StressChaos).
    present None if probe could not run (no client / error) — caller decides.
    """
    if list_crds is None:
        return None, "no_crd_lister"
    try:
        names = [str(n).lower() for n in list_crds()]
    except PermissionError as exc:
        return None, f"insufficient_permissions:{exc}"
    except Exception as exc:
        logger.info("Mesh CRD probe failed: %s", exc)
        return None, str(exc)
    markers = (
        "networkchaos.chaos-mesh.org",
        "networkchaoses.chaos-mesh.org",
        "podchaos.chaos-mesh.org",
        "stresschaos.chaos-mesh.org",
    )
    if any(m in names for m in markers):
        return True, None
    if any("chaos-mesh.org" in n and ("networkchaos" in n or "podchaos" in n or "stresschaos" in n) for n in names):
        return True, None
    if any(
        n.endswith("networkchaos")
        or n == "networkchaos"
        or n.endswith("stresschaos")
        or n == "stresschaos"
        for n in names
    ):
        return True, None
    return False, None


# --- START MODIFICATION ---
# PR5: fault-specific Mesh CRD markers (NetworkChaos ≠ StressChaos).
_FAULT_CRD_MARKERS: dict[FaultType, tuple[str, ...]] = {
    FaultType.NETWORK_LATENCY: (
        "networkchaos.chaos-mesh.org",
        "networkchaoses.chaos-mesh.org",
    ),
    FaultType.PACKET_LOSS: (
        "networkchaos.chaos-mesh.org",
        "networkchaoses.chaos-mesh.org",
    ),
    FaultType.RESOURCE_EXHAUSTION: (
        "stresschaos.chaos-mesh.org",
        "stresschaoses.chaos-mesh.org",
    ),
    FaultType.PROCESS_KILL: ("podchaos.chaos-mesh.org",),
    FaultType.SERVICE_FAILURE: ("podchaos.chaos-mesh.org",),
    FaultType.NODE_FAILURE: ("podchaos.chaos-mesh.org",),
    FaultType.POD_FAILURE: ("podchaos.chaos-mesh.org",),
    FaultType.CONTAINER_KILL: ("podchaos.chaos-mesh.org",),
    **{getattr(FaultType, name): ("networkchaos.chaos-mesh.org", "networkchaoses.chaos-mesh.org") for name in
       ("PACKET_CORRUPT", "PACKET_DUPLICATE", "BANDWIDTH_LIMIT", "NETWORK_PARTITION")},
}

_FAULT_RBAC_RESOURCES: dict[FaultType, tuple[str, ...]] = {
    FaultType.NETWORK_LATENCY: ("networkchaos",),
    FaultType.PACKET_LOSS: ("networkchaos",),
    FaultType.RESOURCE_EXHAUSTION: ("stresschaos",),
    FaultType.PROCESS_KILL: ("podchaos",),
    FaultType.SERVICE_FAILURE: ("podchaos",),
    FaultType.NODE_FAILURE: ("podchaos",),
    FaultType.POD_FAILURE: ("podchaos",),
    FaultType.PACKET_CORRUPT: ("networkchaos",),
    FaultType.PACKET_DUPLICATE: ("networkchaos",),
    FaultType.BANDWIDTH_LIMIT: ("networkchaos",),
    FaultType.NETWORK_PARTITION: ("networkchaos",),
    FaultType.CONTAINER_KILL: ("podchaos",),
}


def crd_markers_for_fault(fault_type: FaultType) -> tuple[str, ...]:
    return _FAULT_CRD_MARKERS.get(fault_type, ())


def rbac_resources_for_fault(fault_type: FaultType) -> tuple[str, ...]:
    return _FAULT_RBAC_RESOURCES.get(fault_type, ())


def probe_crd_for_fault(
    fault_type: FaultType,
    *,
    list_crds: Optional[Callable[[], Sequence[str]]] = None,
) -> tuple[Optional[bool], Optional[str]]:
    """
    Fault-specific CRD presence.

    RESOURCE_EXHAUSTION requires stresschaos; network faults require networkchaos.
    Generic Mesh presence (probe_mesh_crds) is not sufficient for Arm readiness.
    """
    markers = crd_markers_for_fault(fault_type)
    if not markers:
        # Non-Mesh / unknown — defer to generic mesh probe semantics.
        return probe_mesh_crds(list_crds=list_crds)
    if list_crds is None:
        return None, "no_crd_lister"
    try:
        names = [str(n).lower() for n in list_crds()]
    except PermissionError as exc:
        return None, f"insufficient_permissions:{exc}"
    except Exception as exc:
        logger.info("Fault CRD probe failed (%s): %s", fault_type.value, exc)
        return None, str(exc)
    if any(m in names for m in markers):
        return True, None
    # substring fallback (pluralized CRD names)
    key = markers[0].split(".")[0]  # e.g. stresschaos
    if any(key in n and "chaos-mesh" in n for n in names):
        return True, None
    if any(n.endswith(key) or n == key for n in names):
        return True, None
    return False, None
# --- END MODIFICATION ---


def probe_mesh_controller(
    *,
    check: Optional[Callable[[], bool]] = None,
) -> DependencyHealth:
    """Probe Chaos Mesh controller health (injectable for unit tests)."""
    if check is None:
        return DependencyHealth(controller_healthy=None, error="no_controller_probe")
    try:
        ok = bool(check())
        if ok:
            return DependencyHealth(controller_healthy=True, error=None)
        return DependencyHealth(
            controller_healthy=False,
            error="Chaos Mesh controller unhealthy or not found",
        )
    except PermissionError as exc:
        return DependencyHealth(
            controller_healthy=None,
            error=f"insufficient_permissions:{exc}",
        )
    except Exception as exc:
        return DependencyHealth(controller_healthy=None, error=str(exc))


def probe_run_rbac(
    *,
    check: Optional[Callable[[], bool]] = None,
) -> RunRbacProbe:
    """Probe run RBAC (create/delete/get CRs + list pods)."""
    if check is None:
        return RunRbacProbe(ok=None, error="no_rbac_probe")
    try:
        ok = bool(check())
        if ok:
            return RunRbacProbe(ok=True, error=None)
        return RunRbacProbe(
            ok=False,
            error="insufficient run RBAC for Mesh CR create/delete/get or list pods",
        )
    except PermissionError as exc:
        return RunRbacProbe(ok=False, error=f"insufficient_permissions:{exc}")
    except Exception as exc:
        return RunRbacProbe(ok=None, error=str(exc))


def evaluate_target_injectable(
    target_name: Optional[str],
    *,
    namespace: Optional[str] = None,
    target_resolvable: Optional[bool] = None,
    blocked_namespaces: Optional[Sequence[str]] = None,
) -> tuple[Optional[bool], Optional[str]]:
    """
    Target gate: system-service block + namespace block + selector resolvability.

    ``target_resolvable`` must be explicitly True for ready. None (unprobed) or
    False → not injectable. Missing probe must never default to ready.
    """
    if not target_name or not str(target_name).strip():
        return False, "target name missing"
    ns = (namespace or "default").strip() or "default"
    blocked = {str(x).strip() for x in (blocked_namespaces or ()) if x and str(x).strip()}
    if ns in blocked:
        return False, f"namespace {ns!r} is blocked for inject"
    if is_non_injectable_service(target_name):
        return False, f"target {target_name!r} is system/infra (non-injectable)"
    if target_resolvable is None:
        return False, (
            f"target {target_name!r} selector/namespace not verified; "
            "Arm blocked until probe succeeds"
        )
    if target_resolvable is False:
        return False, f"target {target_name!r} selector not resolvable in {ns!r}"
    return True, None


def probe_target_match(
    *,
    check: Optional[Callable[[], bool]] = None,
) -> tuple[Optional[bool], Optional[str]]:
    """Returns (matched, error). None matched = probe unavailable / failed."""
    if check is None:
        return None, "no_target_probe"
    try:
        ok = bool(check())
        if ok:
            return True, None
        return False, "no pods matched target selector"
    except PermissionError as exc:
        return None, f"insufficient_permissions:{exc}"
    except Exception as exc:
        return None, str(exc)


def evaluate_fault_capability(
    fault_type: FaultType,
    *,
    mesh_present: Optional[bool] = None,
    mesh_probe_error: Optional[str] = None,
    controller_healthy: Optional[bool] = None,
    controller_error: Optional[str] = None,
    run_rbac_ok: Optional[bool] = None,
    run_rbac_error: Optional[str] = None,
    target_ok: Optional[bool] = None,
    target_error: Optional[str] = None,
    chaos_backend: str = "chaosmesh",
) -> CapabilityReport:
    """
    Pure evaluation (no I/O). Ready requires adapter + deps + run RBAC + target.
    CRD presence alone is never sufficient for Mesh faults.
    """
    reasons: list[str] = []

    if not adapter_supports_k8s(fault_type):
        reasons.append(f"No K8s executor mapping for fault {fault_type.value}")
        return CapabilityReport(
            fault_type=fault_type,
            state="missing_adapter",
            reasons=reasons,
            mesh_crds_present=mesh_present,
            controller_healthy=controller_healthy,
            run_rbac_ok=run_rbac_ok,
            target_ok=target_ok,
            can_prepare=False,
            can_run=False,
        )

    # Target gate applies to all inject paths — unverified (None) is not ready.
    if target_ok is not True:
        reasons.append(target_error or "target selector/namespace not verified")
        state: ReadinessState = (
            "insufficient_permissions"
            if target_error and "insufficient_permissions" in target_error
            else "requires_setup"
        )
        return CapabilityReport(
            fault_type=fault_type,
            state=state,
            reasons=reasons,
            mesh_crds_present=mesh_present,
            controller_healthy=controller_healthy,
            run_rbac_ok=run_rbac_ok,
            target_ok=target_ok,
            can_prepare=False,
            can_run=False,
        )

    kill_like = fault_type in {
        FaultType.PROCESS_KILL,
        FaultType.SERVICE_FAILURE,
        FaultType.NODE_FAILURE,
    }
    if kill_like and chaos_backend == "delete_pod":
        if run_rbac_ok is False or (
            run_rbac_error and "insufficient_permissions" in (run_rbac_error or "")
        ):
            reasons.append(run_rbac_error or "insufficient run RBAC for delete_pod")
            return CapabilityReport(
                fault_type=fault_type,
                state="insufficient_permissions",
                reasons=reasons,
                mesh_crds_present=mesh_present,
                run_rbac_ok=False,
                target_ok=target_ok,
                can_prepare=False,
                can_run=False,
            )
        return CapabilityReport(
            fault_type=fault_type,
            state="ready",
            reasons=["delete_pod backend supports process/service kill"],
            mesh_crds_present=mesh_present,
            run_rbac_ok=run_rbac_ok,
            target_ok=True,
            can_prepare=False,
            can_run=True,
        )

    needs_mesh = mesh_required(fault_type) or (
        kill_like and chaos_backend != "delete_pod"
    )
    if needs_mesh:
        if mesh_probe_error and "insufficient_permissions" in mesh_probe_error:
            reasons.append(mesh_probe_error)
            return CapabilityReport(
                fault_type=fault_type,
                state="insufficient_permissions",
                reasons=reasons,
                mesh_crds_present=mesh_present,
                controller_healthy=controller_healthy,
                run_rbac_ok=run_rbac_ok,
                target_ok=target_ok,
                can_prepare=False,
                can_run=False,
            )
        if controller_error and "insufficient_permissions" in (controller_error or ""):
            reasons.append(controller_error)
            return CapabilityReport(
                fault_type=fault_type,
                state="insufficient_permissions",
                reasons=reasons,
                mesh_crds_present=mesh_present,
                controller_healthy=controller_healthy,
                run_rbac_ok=run_rbac_ok,
                target_ok=target_ok,
                can_prepare=False,
                can_run=False,
            )
        if run_rbac_ok is False or (
            run_rbac_error and "insufficient_permissions" in (run_rbac_error or "")
        ):
            reasons.append(run_rbac_error or "insufficient run RBAC")
            return CapabilityReport(
                fault_type=fault_type,
                state="insufficient_permissions",
                reasons=reasons,
                mesh_crds_present=mesh_present,
                controller_healthy=controller_healthy,
                run_rbac_ok=False,
                target_ok=target_ok,
                can_prepare=False,
                can_run=False,
            )
        if mesh_present is False:
            markers = crd_markers_for_fault(fault_type)
            if markers:
                reasons.append(
                    f"required Mesh CRD not found for {fault_type.value}: {markers[0]}"
                )
            else:
                reasons.append("Chaos Mesh CRDs not found on target cluster")
            return CapabilityReport(
                fault_type=fault_type,
                state="requires_setup",
                reasons=reasons,
                mesh_crds_present=False,
                controller_healthy=controller_healthy,
                run_rbac_ok=run_rbac_ok,
                target_ok=target_ok,
                can_prepare=True,
                can_run=False,
            )
        if mesh_present is None:
            reasons.append(
                mesh_probe_error
                or "Chaos Mesh CRD presence not verified; Arm blocked until probe succeeds"
            )
            return CapabilityReport(
                fault_type=fault_type,
                state="requires_setup",
                reasons=reasons,
                mesh_crds_present=None,
                controller_healthy=controller_healthy,
                run_rbac_ok=run_rbac_ok,
                target_ok=target_ok,
                can_prepare=True,
                can_run=False,
            )
        # CRDs present — still require controller health + run RBAC.
        if controller_healthy is False:
            reasons.append(controller_error or "Chaos Mesh controller unhealthy")
            return CapabilityReport(
                fault_type=fault_type,
                state="requires_setup",
                reasons=reasons,
                mesh_crds_present=True,
                controller_healthy=False,
                run_rbac_ok=run_rbac_ok,
                target_ok=target_ok,
                can_prepare=True,
                can_run=False,
            )
        if controller_healthy is None:
            reasons.append(
                controller_error
                or "Chaos Mesh controller health not verified; Arm blocked"
            )
            return CapabilityReport(
                fault_type=fault_type,
                state="requires_setup",
                reasons=reasons,
                mesh_crds_present=True,
                controller_healthy=None,
                run_rbac_ok=run_rbac_ok,
                target_ok=target_ok,
                can_prepare=True,
                can_run=False,
            )
        if run_rbac_ok is None:
            reasons.append(
                run_rbac_error or "Run RBAC not verified; Arm blocked until probe succeeds"
            )
            return CapabilityReport(
                fault_type=fault_type,
                state="insufficient_permissions",
                reasons=reasons,
                mesh_crds_present=True,
                controller_healthy=True,
                run_rbac_ok=None,
                target_ok=target_ok,
                can_prepare=False,
                can_run=False,
            )

    return CapabilityReport(
        fault_type=fault_type,
        state="ready",
        reasons=["adapter, dependency health, run RBAC, and target checks passed"],
        mesh_crds_present=mesh_present,
        controller_healthy=controller_healthy,
        run_rbac_ok=run_rbac_ok,
        target_ok=True,
        can_prepare=bool(mesh_present),
        can_run=True,
    )


def evaluate_experiment_capability(
    fault_types: Sequence[FaultType],
    *,
    mesh_present: Optional[bool] = None,
    mesh_probe_error: Optional[str] = None,
    controller_healthy: Optional[bool] = None,
    controller_error: Optional[str] = None,
    run_rbac_ok: Optional[bool] = None,
    run_rbac_error: Optional[str] = None,
    target_ok: Optional[bool] = None,
    target_error: Optional[str] = None,
    chaos_backend: str = "chaosmesh",
) -> CapabilityReport:
    """Worst-case aggregate across faults on one experiment."""
    reports = [
        evaluate_fault_capability(
            ft,
            mesh_present=mesh_present,
            mesh_probe_error=mesh_probe_error,
            controller_healthy=controller_healthy,
            controller_error=controller_error,
            run_rbac_ok=run_rbac_ok,
            run_rbac_error=run_rbac_error,
            target_ok=target_ok,
            target_error=target_error,
            chaos_backend=chaos_backend,
        )
        for ft in fault_types
    ]
    if not reports:
        return CapabilityReport(
            fault_type=FaultType.NETWORK_LATENCY,
            state="missing_adapter",
            reasons=["experiment has no faults"],
        )
    priority = {
        "missing_adapter": 0,
        "insufficient_permissions": 1,
        "requires_setup": 2,
        "ready": 3,
    }
    worst = min(reports, key=lambda r: priority[r.state])
    if len(reports) == 1:
        return worst
    reasons: list[str] = []
    for r in reports:
        reasons.extend(r.reasons)
    return CapabilityReport(
        fault_type=worst.fault_type,
        state=worst.state,
        reasons=reasons,
        mesh_crds_present=worst.mesh_crds_present,
        controller_healthy=worst.controller_healthy,
        run_rbac_ok=worst.run_rbac_ok,
        target_ok=worst.target_ok,
        can_prepare=any(r.can_prepare for r in reports),
        can_run=all(r.can_run for r in reports) if all(r.state == "ready" for r in reports) else False,
    )


def default_crd_lister_from_settings(settings: Any) -> Optional[Callable[[], Sequence[str]]]:
    """Best-effort CRD name list via native client; None if unavailable."""
    try:
        inject = getattr(settings, "inject", None)
        if inject is None or not getattr(inject, "enabled", False):
            return None
        from chaosgen.modules.k8s_native import NativeK8sBackend

        backend = NativeK8sBackend(
            kubeconfig=getattr(inject, "kubeconfig", None),
            context=getattr(inject, "context", None),
            default_namespace=getattr(inject, "default_namespace", "default") or "default",
            dry_run=True,
        )

        def _list() -> Sequence[str]:
            from kubernetes import client

            api = client.ApiextensionsV1Api(backend._client())
            crds = api.list_custom_resource_definition(_request_timeout=10)
            return [item.metadata.name for item in (crds.items or [])]

        return _list
    except Exception as exc:
        logger.info("CRD lister unavailable: %s", exc)
        return None


def default_controller_probe_from_settings(settings: Any) -> Optional[Callable[[], bool]]:
    """Best-effort: chaos-controller-manager Deployment available replicas >= 1."""
    try:
        inject = getattr(settings, "inject", None)
        if inject is None or not getattr(inject, "enabled", False):
            return None
        from chaosgen.modules.k8s_native import NativeK8sBackend

        backend = NativeK8sBackend(
            kubeconfig=getattr(inject, "kubeconfig", None),
            context=getattr(inject, "context", None),
            default_namespace=getattr(inject, "default_namespace", "default") or "default",
            dry_run=True,
        )

        def _check() -> bool:
            from kubernetes import client

            apps = client.AppsV1Api(backend._client())
            for ns in ("chaos-mesh", "chaos-testing", "kube-system"):
                try:
                    items = apps.list_namespaced_deployment(ns, _request_timeout=10).items or []
                except Exception:
                    continue
                for dep in items:
                    name = (dep.metadata.name or "").lower()
                    if "chaos" in name and "controller" in name:
                        avail = getattr(dep.status, "available_replicas", None) or 0
                        return int(avail) >= 1
            return False

        return _check
    except Exception as exc:
        logger.info("Controller probe unavailable: %s", exc)
        return None


def default_run_rbac_probe_from_settings(
    settings: Any,
    *,
    fault_type: Optional[FaultType] = None,
) -> Optional[Callable[[], bool]]:
    """SelfSubjectAccessReview for Mesh CR verbs + list pods.

    When ``fault_type`` is set, only that fault's CR plurals are checked
    (NetworkChaos vs StressChaos). Without fault_type, checks networkchaos +
    stresschaos (conservative full Mesh run rights).
    """
    try:
        inject = getattr(settings, "inject", None)
        if inject is None or not getattr(inject, "enabled", False):
            return None
        from chaosgen.modules.k8s_native import NativeK8sBackend

        backend = NativeK8sBackend(
            kubeconfig=getattr(inject, "kubeconfig", None),
            context=getattr(inject, "context", None),
            default_namespace=getattr(inject, "default_namespace", "default") or "default",
            dry_run=True,
        )
        ns = getattr(inject, "default_namespace", "default") or "default"
        if fault_type is not None:
            resources = list(rbac_resources_for_fault(fault_type)) or ["networkchaos"]
        else:
            resources = ["networkchaos", "stresschaos"]

        def _check() -> bool:
            from kubernetes import client

            auth = client.AuthorizationV1Api(backend._client())
            reviews: list[tuple[str, str, str]] = []
            for resource in resources:
                for verb in ("create", "delete", "get"):
                    reviews.append(("chaos-mesh.org", resource, verb))
            reviews.append(("", "pods", "list"))
            for group, resource, verb in reviews:
                body = client.V1SelfSubjectAccessReview(
                    spec=client.V1SelfSubjectAccessReviewSpec(
                        resource_attributes=client.V1ResourceAttributes(
                            group=group or None,
                            resource=resource,
                            verb=verb,
                            namespace=ns,
                        )
                    )
                )
                result = auth.create_self_subject_access_review(body, _request_timeout=10)
                if not getattr(getattr(result, "status", None), "allowed", False):
                    return False
            return True

        return _check
    except Exception as exc:
        logger.info("RBAC probe unavailable: %s", exc)
        return None


def default_target_probe_from_settings(
    settings: Any, target: Any
) -> Optional[Callable[[], bool]]:
    """Resolve a selector only when at least one matching pod is Running and Ready."""
    try:
        inject = getattr(settings, "inject", None)
        if inject is None or not getattr(inject, "enabled", False):
            return None
        from chaosgen.modules.k8s_native import NativeK8sBackend

        tname = getattr(target, "name", None)
        if not tname:
            return None
        ns = getattr(target, "namespace", None) or getattr(inject, "default_namespace", "default") or "default"
        label_key = getattr(inject, "label_key", None) or "app"
        selector_map = getattr(target, "selector", None)
        # --- START MODIFICATION ---
        # Pin metadata (PR4) is not a Kubernetes label; strip before list probe.
        _non_label = {
            "pinned_pod",
            "pod_name",
            "pod_uid",
            "pod_ip",
            "uid",
            "ip",
        }
        if isinstance(selector_map, dict) and selector_map:
            label_items = [
                (k, v)
                for k, v in selector_map.items()
                if k not in _non_label and v is not None and str(v) != ""
            ]
            if label_items:
                sel = ",".join(f"{k}={v}" for k, v in label_items)
            else:
                sel = f"{label_key}={tname}"
        else:
            sel = f"{label_key}={tname}"
        # --- END MODIFICATION ---

        backend = NativeK8sBackend(
            kubeconfig=getattr(inject, "kubeconfig", None),
            context=getattr(inject, "context", None),
            default_namespace=ns,
            dry_run=True,
        )

        def _check() -> bool:
            from kubernetes import client

            api = backend._client()
            v1 = client.CoreV1Api(api)
            items = (
                v1.list_namespaced_pod(
                    ns, label_selector=sel, _request_timeout=10
                ).items
                or []
            )
            if not items and not getattr(target, "selector", None):
                # No pod carries <label_key>=<name>: the workload of that name may label its pods its own way.
                from chaosgen.ucal.workload_selector import workload_match_labels

                labels = workload_match_labels(api, ns, tname)
                if labels and labels != {label_key: tname}:
                    own = ",".join(f"{k}={v}" for k, v in sorted(labels.items()))
                    items = v1.list_namespaced_pod(ns, label_selector=own, _request_timeout=10).items or []
                    if _any_ready(items):
                        target.selector = labels  # what Check, the translator and the manifest then select
                        return True
                    return False
            return _any_ready(items)

        def _any_ready(items: list) -> bool:
            # MODIFIED: a Pending, terminating, or unready pod is not an
            # executable target even when its labels match the selector.
            for pod in items:
                metadata = getattr(pod, "metadata", None)
                status = getattr(pod, "status", None)
                if getattr(metadata, "deletion_timestamp", None) is not None:
                    continue
                if getattr(status, "phase", None) != "Running":
                    continue
                conditions = getattr(status, "conditions", None) or []
                if any(
                    getattr(condition, "type", None) == "Ready"
                    and getattr(condition, "status", None) == "True"
                    for condition in conditions
                ):
                    return True
            return False

        return _check
    except Exception as exc:
        logger.info("Target probe unavailable: %s", exc)
        return None


def annotate_experiments_readiness(
    experiments: list[Any],
    *,
    settings: Any = None,
    list_crds: Optional[Callable[[], Sequence[str]]] = None,
    check_controller: Optional[Callable[[], bool]] = None,
    check_run_rbac: Optional[Callable[[], bool]] = None,
    check_run_rbac_for_fault: Optional[Callable[[FaultType], bool]] = None,
    target_resolvable: Optional[bool] = None,
    resolve_target: Optional[Callable[[Any], bool]] = None,
) -> None:
    """
    Mutate experiments with readiness (fresh probe).

    Target selector/namespace is always evaluated. If ``target_resolvable`` is
    omitted, probes via ``resolve_target`` or settings-backed pod list. Missing
    or failed probe → non-ready (never default ready).

    Mesh CRD and run RBAC are evaluated **per fault type** (NetworkChaos vs
    StressChaos) so a present NetworkChaos CRD cannot mark RESOURCE_EXHAUSTION ready.
    """
    backend = "chaosmesh"
    blocked: list[str] = []
    if settings is not None:
        inject = getattr(settings, "inject", None)
        if inject is not None:
            backend = getattr(inject, "chaos_backend", "chaosmesh") or "chaosmesh"
        safety = getattr(settings, "safety", None)
        if safety is not None:
            blocked = list(getattr(safety, "blocked_namespaces", None) or [])

    lister = list_crds
    if lister is None and settings is not None:
        lister = default_crd_lister_from_settings(settings)

    ctrl_check = check_controller
    if ctrl_check is None and settings is not None:
        ctrl_check = default_controller_probe_from_settings(settings)
    dep = probe_mesh_controller(check=ctrl_check)

    for exp in experiments:
        fts = [f.fault_type for f in (exp.faults or [])]
        target = getattr(exp, "target", None)
        tname = getattr(target, "name", None) if target is not None else None
        tns = (
            getattr(target, "namespace", None) if target is not None else None
        ) or "default"

        resolvable = target_resolvable
        probe_err: Optional[str] = None
        if resolvable is None:
            check: Optional[Callable[[], bool]] = None
            if resolve_target is not None:
                check = lambda e=exp: bool(resolve_target(e))
            elif settings is not None and target is not None:
                check = default_target_probe_from_settings(settings, target)
            matched, probe_err = probe_target_match(check=check)
            if matched is True:
                resolvable = True
            elif matched is False:
                resolvable = False
            else:
                resolvable = None

        target_ok, target_err = evaluate_target_injectable(
            tname,
            namespace=tns,
            target_resolvable=resolvable,
            blocked_namespaces=blocked,
        )
        # MODIFIED: live Arm requires an operator-classified application
        # workload; anomaly attribution or pod labels alone do not grant it.
        if settings is not None and getattr(getattr(settings, "inject", None), "enabled", False):
            from chaosgen.advisor.chaos_eligibility import target_role_block_reason
            from chaosgen.config.infra_id import resolve_infra_id_from_settings

            role_error = target_role_block_reason(
                tname, tns, getattr(getattr(settings, "safety", None), "target_roles", None),
                resolve_infra_id_from_settings(settings),
            )
            if role_error:
                target_ok, target_err = False, role_error
        if target_err is None and probe_err and target_ok is not True:
            target_err = probe_err

        # --- START MODIFICATION ---
        # Per-fault CRD + RBAC (PR5 StressChaos must not inherit NetworkChaos readiness).
        if not fts:
            report = CapabilityReport(
                fault_type=FaultType.NETWORK_LATENCY,
                state="missing_adapter",
                reasons=["experiment has no faults"],
            )
        else:
            fault_reports: list[CapabilityReport] = []
            for ft in fts:
                mesh_present, mesh_err = probe_crd_for_fault(ft, list_crds=lister)
                if check_run_rbac_for_fault is not None:
                    rbac = probe_run_rbac(
                        check=lambda f=ft: bool(check_run_rbac_for_fault(f))
                    )
                elif check_run_rbac is not None:
                    rbac = probe_run_rbac(check=check_run_rbac)
                elif settings is not None:
                    rbac = probe_run_rbac(
                        check=default_run_rbac_probe_from_settings(
                            settings, fault_type=ft
                        )
                    )
                else:
                    rbac = probe_run_rbac(check=None)
                fault_reports.append(
                    evaluate_fault_capability(
                        ft,
                        mesh_present=mesh_present,
                        mesh_probe_error=mesh_err,
                        controller_healthy=dep.controller_healthy,
                        controller_error=dep.error,
                        run_rbac_ok=rbac.ok,
                        run_rbac_error=rbac.error,
                        target_ok=target_ok,
                        target_error=target_err,
                        chaos_backend=backend,
                    )
                )
            priority = {
                "missing_adapter": 0,
                "insufficient_permissions": 1,
                "requires_setup": 2,
                "ready": 3,
            }
            worst = min(fault_reports, key=lambda r: priority[r.state])
            reasons = []
            for r in fault_reports:
                reasons.extend(r.reasons)
            report = CapabilityReport(
                fault_type=worst.fault_type,
                state=worst.state,
                reasons=reasons,
                mesh_crds_present=worst.mesh_crds_present,
                controller_healthy=worst.controller_healthy,
                run_rbac_ok=worst.run_rbac_ok,
                target_ok=worst.target_ok,
                can_prepare=any(r.can_prepare for r in fault_reports),
                can_run=(
                    all(r.can_run for r in fault_reports)
                    if all(r.state == "ready" for r in fault_reports)
                    else False
                ),
            )
        # --- END MODIFICATION ---
        from chaosgen.schemas.faults import unsupported_dose_reason

        dose_errors = [reason for reason in map(unsupported_dose_reason, exp.faults or []) if reason]
        if dose_errors:
            report = CapabilityReport(fault_type=report.fault_type, state="missing_adapter",
                                      reasons=dose_errors, can_run=False)
        if len(exp.faults or []) > 1:
            report = CapabilityReport(
                fault_type=report.fault_type, state="missing_adapter", can_run=False,
                reasons=["Several faults on one service are not supported yet. Queue them as separate scripts."],
            )
        exp.readiness_state = report.state
        exp.readiness_reasons = list(report.reasons)
