"""Typed telemetry identities used before any runtime target is materialized."""

from __future__ import annotations

from collections.abc import Mapping
from enum import Enum

from pydantic import BaseModel


class EntityKind(str, Enum):
    SERVICE = "service"
    DEPLOYMENT = "deployment"
    POD = "pod"
    NODE = "node"
    HOST = "host"
    SYSTEM = "system"
    UNKNOWN = "unknown"


class EntityIdentity(BaseModel):
    kind: EntityKind
    name: str
    namespace: str | None = None
    source: str
    targetable: bool = False


def identity_from_labels(labels: Mapping[str, str], *, source: str) -> EntityIdentity:
    """Resolve the strongest observed identity; observation alone never proves targetability."""

    namespace = labels.get("namespace") or labels.get("kubernetes_namespace_name")
    candidates = (
        (EntityKind.DEPLOYMENT, "deployment"),
        (EntityKind.POD, "pod"),
        (EntityKind.NODE, "node"),
        (EntityKind.HOST, "host"),
        (EntityKind.SERVICE, "service"),
        (EntityKind.SERVICE, "service_name"),
        (EntityKind.SERVICE, "app"),
    )
    for kind, key in candidates:
        value = str(labels.get(key) or "").strip()
        if value and value != "_system":
            return EntityIdentity(
                kind=kind,
                name=value,
                namespace=namespace,
                source=source,
                targetable=False,
            )
    return EntityIdentity(
        kind=EntityKind.SYSTEM,
        name="_system",
        namespace=namespace,
        source=source,
        targetable=False,
    )
