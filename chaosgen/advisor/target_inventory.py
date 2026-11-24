"""Read-only Kubernetes inventory; target names alone are never execution proof."""

from __future__ import annotations

import hashlib
import json
import subprocess
from datetime import datetime, timezone

from pydantic import BaseModel, ConfigDict

from chaosgen.schemas.faults import TargetSpec, TargetType


# --- START MODIFICATION ---
# Concrete inventory is always tied to a cluster identity and explicit namespace.
class TargetSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    connect_id: str
    cluster_fingerprint: str
    namespace: str
    kind: str
    name: str
    uid: str
    resource_version: str
    selector: dict[str, str]
    pod_uids: tuple[str, ...]
    owner_uids: tuple[str, ...]
    captured_at: datetime

    @property
    def identity_hash(self) -> str:
        payload = self.model_dump(mode="json", exclude={"captured_at"})
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()

    def target(self) -> TargetSpec:
        return TargetSpec(type=TargetType.POD, name=self.name, namespace=self.namespace,
                          selector=self.selector)


def resolve_inventory_target(items: list[dict], *, name: str, namespace: str,
                             connect_id: str, fingerprint: str) -> TargetSnapshot:
    if not name or name == "_system" or not namespace or not connect_id or not fingerprint:
        raise ValueError("Target scope or cluster identity is unverified")
    objects = [obj for obj in items if obj.get("metadata", {}).get("namespace") == namespace]
    eligible = {"Service", "Deployment", "StatefulSet", "DaemonSet", "Pod"}
    matches = [obj for obj in objects if obj.get("kind") in eligible
               and obj.get("metadata", {}).get("name") == name]
    # Service and workload sharing a name are acceptable only via the Service's selector.
    services = [obj for obj in matches if obj["kind"] == "Service"]
    if services:
        matches = services
    if len(matches) != 1:
        raise ValueError("Logical target missing or ambiguous in live inventory")
    obj = matches[0]
    meta, spec = obj["metadata"], obj.get("spec", {})
    selector = spec.get("selector", {})
    if obj["kind"] != "Service":
        if selector.get("matchExpressions"):
            raise ValueError("Expression selector requires an explicit adapter")
        selector = selector.get("matchLabels", {})
    if obj["kind"] == "Pod":
        # A broad label selector would silently target siblings of a concrete pod.
        raise ValueError("Direct Pod requires exact-name executor selection")
    if not selector:
        raise ValueError("Target has no verified label selector")
    pods = [pod for pod in objects if pod.get("kind") == "Pod"
            and all(pod.get("metadata", {}).get("labels", {}).get(k) == v for k, v in selector.items())]
    if not pods:
        raise ValueError("Target selector matches no live Pods")
    index = {o.get("metadata", {}).get("uid"): o for o in objects}
    owners = set()
    for pod in pods:
        if pod.get("metadata", {}).get("deletionTimestamp") or not any(
            c.get("type") == "Ready" and c.get("status") == "True"
            for c in pod.get("status", {}).get("conditions", [])
        ):
            raise ValueError("Target Pod is not ready or is terminating")
        current, seen = pod, set()
        while current.get("metadata", {}).get("ownerReferences"):
            refs = [r for r in current["metadata"]["ownerReferences"] if r.get("controller")]
            if len(refs) != 1 or refs[0].get("uid") not in index:
                raise ValueError("Owner chain cannot be verified")
            uid = refs[0]["uid"]
            if uid in seen:
                raise ValueError("Cyclic owner chain")
            seen.add(uid)
            owners.add(uid)
            current = index[uid]
        if obj["kind"] != "Service" and meta.get("uid") not in seen:
            raise ValueError("Selector matches a Pod owned by another workload")
    pod_uids = tuple(sorted(p["metadata"].get("uid", "") for p in pods))
    if not meta.get("uid") or not meta.get("resourceVersion") or not all(pod_uids):
        raise ValueError("Inventory UID/version is missing")
    return TargetSnapshot(connect_id=connect_id, cluster_fingerprint=fingerprint,
                          namespace=namespace, kind=obj["kind"], name=name,
                          uid=meta["uid"], resource_version=meta["resourceVersion"],
                          selector=selector, pod_uids=pod_uids, owner_uids=tuple(sorted(owners)),
                          captured_at=datetime.now(timezone.utc))


class KubernetesInventory:
    def __init__(self, *, kubeconfig: str, context: str, connect_id: str):
        if not kubeconfig or not context or not connect_id:
            raise ValueError("Explicit Connect kubeconfig/context required")
        self.base = ["kubectl", "--kubeconfig", kubeconfig, "--context", context]
        self.connect_id = connect_id

    def _get(self, args: list[str]) -> dict:
        result = subprocess.run(self.base + args, capture_output=True, text=True, timeout=30, check=False)
        if result.returncode:
            raise ValueError("Read-only Kubernetes inventory probe failed")
        return json.loads(result.stdout)

    def fingerprint(self) -> str:
        uid = self._get(["get", "namespace", "kube-system", "-o", "json"])["metadata"]["uid"]
        config = self._get(["config", "view", "--minify", "-o", "json"])
        server = config["clusters"][0]["cluster"]["server"]
        if not uid or not server:
            raise ValueError("Empty cluster fingerprint")
        return hashlib.sha256(f"{server}|{uid}".encode()).hexdigest()

    def resolve(self, name: str, namespace: str) -> TargetSnapshot:
        before = self.fingerprint()
        data = self._get(["get", "services,deployments,statefulsets,daemonsets,replicasets,pods",
                          "--namespace", namespace, "-o", "json"])
        if self.fingerprint() != before:
            raise ValueError("Cluster identity changed during inventory probe")
        return resolve_inventory_target(data.get("items", []), name=name, namespace=namespace,
                                        connect_id=self.connect_id, fingerprint=before)
# --- END MODIFICATION ---
