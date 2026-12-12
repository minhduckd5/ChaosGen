"""A Kubernetes system as a scenario-generator target (Track B).

The generator speaks one small fault vocabulary (kill, cpu, memory, latency, loss) on named units. For a Kubernetes
system the units are the analysed services and a generated scenario becomes a Chaos Mesh batch, built exactly as the
Run builder builds one (web/src/components/BatchBuilder.tsx buildBatch/faultBody), and is checked by the same batch
Check the Run builder uses. Nothing here injects: the batch still goes through Approve (Send to queue) and Arm.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

FAULTS = ("kill", "cpu", "memory", "latency", "loss")
# The traffic source must keep running: it is how impact is measured (Track A lesson: the client is in the blast radius).
PROTECTED = ("loadgenerator",)
# What a profile observer with only the app's own scrape can see (the school observers: no kube-state-metrics, no
# cAdvisor): a kill as pods missing the scrape, CPU as the JVM's process CPU, latency as the scrape's own time. Memory
# needs a container (cAdvisor) unit; without one only a crash shows, so a stress the app survives has no answer.
SCRAPE_ONLY_FAULTS = ("kill", "cpu", "latency")
NAME = re.compile(r"[^a-z0-9-]+")


@dataclass(frozen=True)
class Unit:
    name: str
    role: str
    allowed_faults: tuple[str, ...]
    ssh_host: Optional[str] = None
    service: Optional[str] = None


@dataclass(frozen=True)
class EntryPoint:
    name: str
    upstream: str = ""


@dataclass(frozen=True)
class Telemetry:
    units: tuple[Unit, ...]
    entry_points: tuple[EntryPoint, ...]
    max_fault_seconds: int


@dataclass
class KubernetesTarget:
    """Duck-types the parts of a saved host profile the generator reads, plus its own ``check``."""
    profile_id: str
    namespace: str
    telemetry: Telemetry
    batch_check: Callable[[dict[str, Any]], dict[str, Any]]
    kind: str = "kubernetes"
    infra_id: Optional[str] = None
    extra: dict[str, Any] = field(default_factory=dict)

    def check(self, request: dict[str, Any], max_parallel: int) -> dict[str, Any]:
        """The batch Check on the Chaos Mesh form of ``request``; the batch rides along for Approve."""
        batch = to_batch(request, self.namespace, self.infra_id,
                         {u.name: u.service for u in self.telemetry.units if u.service})
        units = {u.name: u for u in self.telemetry.units}
        unknown = [f"stage {s} step {i}: {st['fault']} is not a Kubernetes fault the generator can plan"
                   for s, stage in enumerate(request["stages"], 1) for i, st in enumerate(stage["steps"], 1)
                   if st["fault"] not in FAULTS]
        unknown += [f"stage {s} step {i}: {st['unit']} does not allow {st['fault']} on this system"
                    for s, stage in enumerate(request["stages"], 1) for i, st in enumerate(stage["steps"], 1)
                    if st["fault"] in FAULTS and st["fault"] not in getattr(units.get(st["unit"]), "allowed_faults", ())]
        crowded = [f"stage {s}: {len(stage['steps'])} steps, more than {max_parallel} in parallel"
                   for s, stage in enumerate(request["stages"], 1) if len(stage["steps"]) > max_parallel]
        if unknown or crowded:
            return {"valid": False, "content_id": None, "estimated_seconds": None, "batch": batch,
                    "checks": [{"where": "scenario", "check": "faults", "status": "fail", "detail": d}
                               for d in unknown + crowded]}
        return {**self.batch_check(batch), "batch": batch}


def target(profile_id: str, namespace: str, services: list[str], batch_check: Callable[[dict[str, Any]], dict[str, Any]],
           *, entry_points: tuple[str, ...] = (), max_fault_seconds: int = 120,
           infra_id: Optional[str] = None, faults: tuple[str, ...] = FAULTS,
           workloads: Optional[dict[str, str]] = None) -> KubernetesTarget:
    """services: the unit names. workloads: a unit's Kubernetes service when it differs from its name (a container
    unit 'app-container' reads the cAdvisor series of workload 'application')."""
    workloads = workloads or {}
    units = tuple(Unit(name=s, role="protected" if s in PROTECTED else "target",
                       allowed_faults=() if s in PROTECTED else faults, service=workloads.get(s, s)) for s in services)
    return KubernetesTarget(profile_id=profile_id, namespace=namespace, infra_id=infra_id, batch_check=batch_check,
                            telemetry=Telemetry(units=units, entry_points=tuple(EntryPoint(e) for e in entry_points),
                                                max_fault_seconds=max_fault_seconds))


def profile_faults(saved: Any) -> tuple[str, ...]:
    """The faults a saved Kubernetes profile can measure: memory only with a container (cAdvisor) unit."""
    units = getattr(getattr(saved, "telemetry", None), "units", None) or []
    return SCRAPE_ONLY_FAULTS + (("memory",) if any(u.resources == "container" for u in units) else ())


def _fault(step: dict[str, Any]) -> dict[str, Any]:
    seconds, dose = f"{int(step['seconds'])}s", step.get("dose") or 0
    if step["fault"] == "kill":
        return {"fault_type": "process_kill", "duration": seconds}
    if step["fault"] == "cpu":
        return {"fault_type": "resource_exhaustion", "duration": seconds, "cpu_percent": int(dose)}
    if step["fault"] == "memory":
        return {"fault_type": "resource_exhaustion", "duration": seconds, "memory_bytes": f"{int(dose)}Mi"}
    if step["fault"] == "latency":
        return {"fault_type": "network_latency", "duration": seconds, "latency": f"{int(dose)}ms", "jitter": "0ms"}
    if step["fault"] == "loss":
        return {"fault_type": "packet_loss", "duration": seconds, "loss_percentage": float(dose)}
    return {"fault_type": step["fault"], "duration": seconds}  # refused by check(); kept so the batch still renders


def to_batch(request: dict[str, Any], namespace: str, infra_id: Optional[str] = None,
             services: Optional[dict[str, str]] = None) -> dict[str, Any]:
    """The Chaos Mesh batch for a generated scenario, step names as the Run builder makes them. services maps a unit to
    the Kubernetes service it runs as, when the names differ."""
    services = services or {}
    # Cut, then strip: a cut can end on a dash ("productcatalogservice-restart-impact"[:30]), which Check refuses.
    name = NAME.sub("-", request["name"].lower())[:30].strip("-") or "generated"
    stages = []
    for s, stage in enumerate(request["stages"], 1):
        many = len(stage["steps"]) > 1
        stages.append({"steps": [{
            "name": f"{name}-s{s}{chr(97 + i) if many else ''}"[:40],
            "target": {"type": "service", "name": services.get(st["unit"], st["unit"]), "namespace": namespace},
            "faults": [_fault(st)], "rollback": True,
            **({"pinned_infra_id": infra_id} if infra_id else {}),
        } for i, st in enumerate(stage["steps"])]})
    return {"name": name, "description": "Generated from Analyze anomalies; review before Arm.",
            "gap_seconds": int(request.get("gap_seconds", 30)), "stages": stages}
