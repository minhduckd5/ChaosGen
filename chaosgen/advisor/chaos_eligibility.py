"""Analyze-stage chaos eligibility — keep triage signal, block non-injectable targets."""

from __future__ import annotations

import logging
from typing import Iterable, List, Mapping, Optional, Sequence

from chaosgen.schemas.incidents import IncidentCandidate
from chaosgen.schemas.incidents import IncidentVerdict

logger = logging.getLogger(__name__)

# Cluster DNS / control-plane adjacent — never stage HITL inject in the lab.
_DEFAULT_NON_INJECTABLE_SERVICES = frozenset(
    {
        # MODIFIED: reserved telemetry entity, never a Kubernetes workload.
        "_system",
        "coredns",
        "kube-dns",
        "kube-proxy",
        "kube-apiserver",
        "kube-controller-manager",
        "kube-scheduler",
        "etcd",
        "metrics-server",
        "cluster-autoscaler",
        "coredns-autoscaler",
        # MODIFIED: observability collectors remain triage signals, never lab
        # inject targets even when their logs contain real errors.
        "otelcol-contrib",
        "promtail-onprem",
    }
)

_CHAOS_BLOCKED_META = "chaos_blocked"
_CHAOS_BLOCKED_REASON_META = "chaos_blocked_reason"


# --- START MODIFICATION ---
def target_role(
    name: Optional[str], namespace: str, roles: Mapping[str, str] | None,
    infra_id: str | None = None,
) -> str | None:
    """Resolve an operator-owned workload role; never infer it from anomaly text."""
    if not name:
        return None
    normalized = {str(key).strip().lower(): value for key, value in (roles or {}).items()}
    if infra_id:
        return normalized.get(f"{infra_id}|{namespace}/{name}".lower())
    return normalized.get(f"{namespace}/{name}".lower()) or normalized.get(name.lower())


def target_role_block_reason(
    name: Optional[str], namespace: str, roles: Mapping[str, str] | None,
    infra_id: str | None = None,
) -> str | None:
    role = target_role(name, namespace, roles, infra_id)
    if role in ("application", "experiment_subject"):
        return None
    if role is None:
        scope = f"{infra_id}|" if infra_id else ""
        return (f"Target {scope}{namespace}/{name or 'unknown'} has no verified workload role yet. "
                "Set it up in the Catalog (role and success check)")
    return f"Target {namespace}/{name} is a {role} workload; retain anomaly in triage"
# --- END MODIFICATION ---


def is_non_injectable_service(
    service: Optional[str],
    *,
    extra_blocked: Optional[Sequence[str]] = None,
) -> bool:
    """True for kube system/infra service names (case-insensitive)."""
    if not service or not str(service).strip():
        return False
    name = str(service).strip().lower()
    blocked = set(_DEFAULT_NON_INJECTABLE_SERVICES)
    for item in extra_blocked or ():
        if item and str(item).strip():
            blocked.add(str(item).strip().lower())
    if name in blocked:
        return True
    # kube-* prefix covers many control-plane adjacent workloads
    if name.startswith("kube-"):
        return True
    return False


def apply_chaos_eligibility(
    candidates: Iterable[IncidentCandidate],
    *,
    blocked_services: Optional[Sequence[str]] = None,
    target_roles: Mapping[str, str] | None = None,
    namespace: str = "default",
    require_role: bool = False,
    infra_id: str | None = None,
) -> List[IncidentCandidate]:
    """
    Mark non-injectable identities so they stay visible as eligibility findings,
    while blocking describe/compile/HITL staging.
    """
    out: List[IncidentCandidate] = []
    for cand in candidates:
        meta = dict(cand.metadata or {})
        if cand.verdict in (IncidentVerdict.NOISE, IncidentVerdict.TRANSIENT):
            meta.pop(_CHAOS_BLOCKED_META, None)
            meta.pop(_CHAOS_BLOCKED_REASON_META, None)
            out.append(cand.model_copy(update={"metadata": meta}))
            continue
        # MODIFIED: reserved/system identities always take precedence over an
        # operator role so even misconfigured role maps cannot stage them.
        blocked_by_identity = is_non_injectable_service(
            cand.service_target, extra_blocked=blocked_services
        )
        role_reason = (
            target_role_block_reason(cand.service_target, namespace, target_roles, infra_id)
            if require_role else None
        )
        if blocked_by_identity or role_reason:
            reason = (
                f"Service {cand.service_target!r} is system/infra "
                "(non-injectable at analyze); triage only"
            ) if blocked_by_identity else role_reason
            meta[_CHAOS_BLOCKED_META] = True
            meta[_CHAOS_BLOCKED_REASON_META] = reason
            logger.info(
                "Chaos blocked at analyze: cluster=%s service=%s",
                cand.cluster_id,
                cand.service_target,
            )
            out.append(cand.model_copy(update={"metadata": meta}))
        else:
            meta.pop(_CHAOS_BLOCKED_META, None)
            meta.pop(_CHAOS_BLOCKED_REASON_META, None)
            out.append(cand.model_copy(update={"metadata": meta}) if meta != (cand.metadata or {}) else cand)
    return out


def is_chaos_blocked(candidate: IncidentCandidate) -> bool:
    return bool((candidate.metadata or {}).get(_CHAOS_BLOCKED_META))
