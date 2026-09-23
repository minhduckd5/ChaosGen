"""Analyze-stage chaos eligibility — keep triage signal, block non-injectable targets."""

from __future__ import annotations

import logging
from typing import Iterable, List, Optional, Sequence

from chaosgen.schemas.incidents import IncidentCandidate

logger = logging.getLogger(__name__)

# Cluster DNS / control-plane adjacent — never stage HITL inject in the lab.
_DEFAULT_NON_INJECTABLE_SERVICES = frozenset(
    {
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
    }
)

_CHAOS_BLOCKED_META = "chaos_blocked"
_CHAOS_BLOCKED_REASON_META = "chaos_blocked_reason"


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
) -> List[IncidentCandidate]:
    """
    Mark non-injectable services so they stay in triage (REAL/CHRONIC) but
    ``passes_downstream`` is False — no describe/chaos/HITL staging.
    """
    out: List[IncidentCandidate] = []
    for cand in candidates:
        meta = dict(cand.metadata or {})
        if is_non_injectable_service(cand.service_target, extra_blocked=blocked_services):
            reason = (
                f"Service {cand.service_target!r} is system/infra "
                "(non-injectable at analyze); triage only"
            )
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
