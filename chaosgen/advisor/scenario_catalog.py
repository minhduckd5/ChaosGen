"""
Scenario Catalog — pre-built, curated chaos scenarios indexed by ArchitectureType × FaultType.

Each entry is a fully-formed ChaosExperiment ready to pass through the HITL gate.
The catalog serves two purposes:
  1. Immediate value for users without telemetry (no LLM or anomaly data required)
  2. Seeds LLM generation with proven patterns to reduce hallucination risk

Usage:
    catalog = ScenarioCatalog()
    entries = catalog.get(ArchitectureType.MICROSERVICES, FaultType.NETWORK_LATENCY)
    all_ms = catalog.get_all(ArchitectureType.MICROSERVICES)
    results = catalog.search("kafka")
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable

from chaosgen.schemas.discovery import ArchitectureType
from chaosgen.schemas.faults import (
    ChaosExperiment,
    FaultType,
    NetworkFaultSpec,
    ProcessFaultSpec,
    ResourceFaultSpec,
    TargetSpec,
    TargetType,
)

logger = logging.getLogger(__name__)


@dataclass
class CatalogEntry:
    name: str
    description: str
    architecture: ArchitectureType
    fault_type: FaultType
    experiment_factory: Callable[[], ChaosExperiment] | None
    tags: list[str] = field(default_factory=list)
    source: str = "builtin"  # "builtin" | "promoted"
    acceptance_criteria: dict[str, Any] | None = None

    unavailable_reason: str | None = None
    hypothesis: str | None = None  # what should still hold while the fault runs: the claim a run tests

    def build(self) -> ChaosExperiment:
        if self.experiment_factory is None:
            raise ValueError(self.unavailable_reason or "Scenario unavailable")
        return self.experiment_factory()


# ---------------------------------------------------------------------------
# Catalog definition
# ---------------------------------------------------------------------------

def _make_target(name: str, ttype: TargetType, namespace: str = "default") -> TargetSpec:
    return TargetSpec(type=ttype, name=name, namespace=namespace)


def _service(name: str) -> TargetSpec:
    """Templates aim at a workload by name; the operator picks the real one when adding it to a run."""
    return _make_target(name, TargetType.SERVICE)


def _single(name: str, description: str, target: str, fault) -> Callable[[], ChaosExperiment]:
    return lambda: ChaosExperiment(name=name, description=description, target=_service(target),
                                   faults=[fault()], rollback=True)


_CATALOG_ENTRIES: list[CatalogEntry] = [

    # -----------------------------------------------------------------------
    # MICROSERVICES × NETWORK
    # -----------------------------------------------------------------------

    CatalogEntry(
        name="Upstream dependency timeout cascade",
        description=(
            "Add 2000 ms (±200 ms) latency to a downstream service to see whether its callers time out, "
            "trip a circuit breaker, or hang and pass the delay upstream."
        ),
        hypothesis="Callers give up within their own deadline and fail fast; nothing upstream hangs, and "
                   "latency returns to normal when the delay ends.",
        architecture=ArchitectureType.MICROSERVICES,
        fault_type=FaultType.NETWORK_LATENCY,
        tags=["latency", "timeout", "circuit-breaker", "cascading"],
        experiment_factory=_single("upstream-timeout-cascade", "2s latency on a downstream service",
                                   "downstream-service", lambda: NetworkFaultSpec(
                                       fault_type=FaultType.NETWORK_LATENCY, duration="60s",
                                       latency="2000ms", jitter="200ms")),
    ),

    CatalogEntry(
        name="DNS resolution failure for internal service",
        description="Simulate DNS failure to test service discovery resilience.",
        architecture=ArchitectureType.MICROSERVICES,
        fault_type=FaultType.NETWORK_LATENCY,
        tags=["dns", "service-discovery"],
        unavailable_reason=(
            "DNS failure is unavailable: the fault schema has no DNS actuator, and this template "
            "would have injected network latency instead."
        ),
        experiment_factory=lambda: ChaosExperiment(
            name="dns-resolution-failure",
            description="DNS outage for internal service endpoint",
            target=_make_target("internal-service", TargetType.SERVICE),
            faults=[NetworkFaultSpec(
                fault_type=FaultType.NETWORK_LATENCY,
                duration="30s",
                loss_percentage=100.0,
            )],
            rollback=True,
        ),
    ),

    CatalogEntry(
        name="Packet loss on a service's traffic",
        description="Drop 50% of a service's packets to exercise its callers' retries and backoff.",
        hypothesis="Retries with backoff keep most requests succeeding; the error rate stays inside the SLO "
                   "and recovers as soon as the loss stops.",
        architecture=ArchitectureType.MICROSERVICES,
        fault_type=FaultType.PACKET_LOSS,
        tags=["packet-loss", "network", "retry", "backoff"],
        experiment_factory=_single("packet-loss-50", "50% packet loss on a service", "app-service",
                                   lambda: NetworkFaultSpec(fault_type=FaultType.PACKET_LOSS, duration="60s",
                                                            loss_percentage=50.0)),
    ),

    CatalogEntry(
        name="Bandwidth throttle on a service",
        description="Limit a service's egress to 1 mbps: small calls pass, large responses crawl.",
        hypothesis="Requests still complete inside their timeout; large payloads slow down without errors.",
        architecture=ArchitectureType.MICROSERVICES,
        fault_type=FaultType.BANDWIDTH_LIMIT,
        tags=["bandwidth", "network", "throughput", "timeout"],
        experiment_factory=_single("bandwidth-throttle", "1 mbps egress limit on a service", "app-service",
                                   lambda: NetworkFaultSpec(fault_type=FaultType.BANDWIDTH_LIMIT, duration="60s",
                                                            rate="1mbps")),
    ),

    CatalogEntry(
        name="Packet corruption on a service",
        description="Corrupt 20% of a service's packets; TCP drops and resends them, which looks like loss "
                    "with extra latency.",
        hypothesis="Checksums discard the corrupt packets and retransmission hides them: no corrupt data "
                   "reaches the application, only some added latency.",
        architecture=ArchitectureType.MICROSERVICES,
        fault_type=FaultType.PACKET_CORRUPT,
        tags=["corruption", "network", "retry"],
        experiment_factory=_single("packet-corrupt-20", "20% packet corruption on a service", "app-service",
                                   lambda: NetworkFaultSpec(fault_type=FaultType.PACKET_CORRUPT, duration="60s",
                                                            corrupt_percentage=20.0)),
    ),

    CatalogEntry(
        name="Packet duplication on a service",
        description="Duplicate 20% of a service's packets to check that nothing acts on a request twice.",
        hypothesis="TCP absorbs the duplicates: no request is processed twice (no double order, email or "
                   "charge) and error rates do not move.",
        architecture=ArchitectureType.MICROSERVICES,
        fault_type=FaultType.PACKET_DUPLICATE,
        tags=["duplication", "network", "idempotency"],
        experiment_factory=_single("packet-duplicate-20", "20% packet duplication on a service", "app-service",
                                   lambda: NetworkFaultSpec(fault_type=FaultType.PACKET_DUPLICATE, duration="60s",
                                                            duplicate_percentage=20.0)),
    ),

    # -----------------------------------------------------------------------
    # MICROSERVICES × PROCESS / RESOURCE
    # -----------------------------------------------------------------------

    CatalogEntry(
        name="Pod kill: replacement and readiness failover",
        description=(
            "Kill one pod of a service and watch Kubernetes replace it; with several replicas, traffic "
            "should move to the others while it starts."
        ),
        hypothesis="The service has a ready replica again within 60 s; with more than one replica, callers "
                   "see no errors at all.",
        architecture=ArchitectureType.MICROSERVICES,
        fault_type=FaultType.PROCESS_KILL,
        tags=["pod-kill", "replica", "availability", "readiness"],
        experiment_factory=_single("pod-kill-failover", "Kill one pod and wait for its replacement",
                                   "app-service", lambda: ProcessFaultSpec(fault_type=FaultType.PROCESS_KILL,
                                                                           duration="30s", signal="SIGKILL")),
    ),

    CatalogEntry(
        name="Pod failure without replacement",
        description=(
            "Make one pod unavailable for the whole fault without Kubernetes replacing it: the case a pod "
            "kill hides because the replacement starts at once."
        ),
        hypothesis="Remaining replicas or caller retries keep the service answering; a single-replica "
                   "service is expected to fail, which is the finding.",
        architecture=ArchitectureType.MICROSERVICES,
        fault_type=FaultType.POD_FAILURE,
        tags=["pod-failure", "replica", "availability", "redundancy"],
        experiment_factory=_single("pod-failure", "One pod unavailable, not replaced", "app-service",
                                   lambda: ProcessFaultSpec(fault_type=FaultType.POD_FAILURE, duration="30s")),
    ),

    CatalogEntry(
        name="Memory pressure up to an OOM kill",
        description=(
            "Allocate a fixed amount of memory in the target. Set the size above the container's memory "
            "limit to force an OOM kill, or below it to test behaviour under pressure."
        ),
        hypothesis="If the container is OOM-killed it restarts and is ready again within 60 s; callers see "
                   "only brief errors.",
        architecture=ArchitectureType.MICROSERVICES,
        fault_type=FaultType.RESOURCE_EXHAUSTION,
        tags=["oom", "memory", "restart-policy"],
        experiment_factory=_single("memory-oom", "Fixed memory allocation, sized against the pod limit",
                                   "memory-heavy-service", lambda: ResourceFaultSpec(
                                       fault_type=FaultType.RESOURCE_EXHAUSTION, duration="45s",
                                       memory_bytes="512Mi")),
    ),

    # -----------------------------------------------------------------------
    # MODULAR MONOLITH × COUPLING / PROCESS
    # -----------------------------------------------------------------------

    CatalogEntry(
        name="Inter-module API latency under load",
        description=(
            "Inject latency on module-api → module-db path — validates coupling "
            "boundaries and timeout propagation inside a modular monolith."
        ),
        hypothesis="Modules that call module-api time out on their own deadline instead of blocking the "
                   "whole process; unrelated modules keep their normal latency.",
        architecture=ArchitectureType.MODULAR_MONOLITH,
        fault_type=FaultType.NETWORK_LATENCY,
        tags=["module-boundary", "latency", "coupling"],
        experiment_factory=_single("module-api-latency", "Network delay on module-api container", "module-api",
                                   lambda: NetworkFaultSpec(fault_type=FaultType.NETWORK_LATENCY, duration="60s",
                                                            latency="800ms", jitter="100ms")),
    ),

    CatalogEntry(
        name="Module container kill during request burst",
        description=(
            "Kill the primary monolith-app container — validates restart policy, "
            "in-process module recovery, and shared resource contention handling."
        ),
        hypothesis="The container restarts and every module serves again within 60 s; in-flight work is "
                   "retried or reported, not silently lost.",
        architecture=ArchitectureType.MODULAR_MONOLITH,
        fault_type=FaultType.PROCESS_KILL,
        tags=["module-boundary", "restart", "container"],
        experiment_factory=_single("module-container-kill", "SIGKILL on monolith-app container", "monolith-app",
                                   lambda: ProcessFaultSpec(fault_type=FaultType.PROCESS_KILL, duration="30s",
                                                            signal="SIGKILL")),
    ),

    # -----------------------------------------------------------------------
    # MONOLITH × RESOURCE
    # -----------------------------------------------------------------------

    CatalogEntry(
        name="Disk fill to 95% under write-heavy load",
        description=(
            "Consume disk space to 95% capacity — validates graceful degradation "
            "and alerting when storage is near full."
        ),
        architecture=ArchitectureType.MONOLITH,
        fault_type=FaultType.RESOURCE_EXHAUSTION,
        tags=["disk", "storage", "alerting"],
        experiment_factory=None,
        unavailable_reason="Disk fill is unavailable because the fault schema has no disk actuator.",
    ),

    CatalogEntry(
        name="CPU starvation under concurrent requests",
        description=(
            "Load one CPU worker to 90% in the app. Run your load generator at the same time: without "
            "traffic this only shows the CPU rising."
        ),
        hypothesis="Requests slow but keep succeeding; with an autoscaler configured, it adds replicas.",
        architecture=ArchitectureType.MONOLITH,
        fault_type=FaultType.RESOURCE_EXHAUSTION,
        tags=["cpu", "load", "autoscaling"],
        experiment_factory=_single("cpu-starvation", "CPU starvation at 90% under concurrent requests",
                                   "monolith-app", lambda: ResourceFaultSpec(
                                       fault_type=FaultType.RESOURCE_EXHAUSTION, duration="90s", cpu_percent=90)),
    ),

    # -----------------------------------------------------------------------
    # EVENT-DRIVEN × NETWORK / PROCESS
    # -----------------------------------------------------------------------

    CatalogEntry(
        name="Kafka broker unavailability with consumer group",
        description=(
            "Kill Kafka broker process — validates consumer group rebalancing, "
            "offset commit behaviour, and dead-letter queue activation."
        ),
        hypothesis="Consumers rebalance onto the remaining brokers and resume from their committed offsets; "
                   "no message is lost or processed twice.",
        architecture=ArchitectureType.EVENT_DRIVEN,
        fault_type=FaultType.PROCESS_KILL,
        tags=["kafka", "broker", "consumer-group", "dlq"],
        experiment_factory=_single("kafka-broker-kill", "Kafka broker SIGKILL to test consumer failover", "kafka",
                                   lambda: ProcessFaultSpec(fault_type=FaultType.PROCESS_KILL, duration="30s",
                                                            signal="SIGKILL")),
    ),

    CatalogEntry(
        name="Slow consumer building up lag",
        description=(
            "Slow a consumer's network by 500 ms so messages arrive faster than it handles them. This "
            "approximates a message flood; there is no actuator that produces messages."
        ),
        hypothesis="Lag grows and raises an alert, backpressure holds, and the consumer catches up after the "
                   "delay ends without dropping messages.",
        architecture=ArchitectureType.EVENT_DRIVEN,
        fault_type=FaultType.NETWORK_LATENCY,
        tags=["consumer-lag", "backpressure", "lag", "dlq"],
        experiment_factory=_single("slow-consumer", "500 ms latency on a message consumer", "message-consumer",
                                   lambda: NetworkFaultSpec(fault_type=FaultType.NETWORK_LATENCY, duration="90s",
                                                            latency="500ms")),
    ),

    # -----------------------------------------------------------------------
    # CLIENT-SERVER × NETWORK
    # -----------------------------------------------------------------------

    CatalogEntry(
        name="Server overload under concurrent client connections",
        description=(
            "Exhaust server CPU while multiple clients connect — validates "
            "connection queuing, rejection policy, and client timeout handling."
        ),
        hypothesis="The server queues or rejects connections cleanly and clients get a fast error, not a "
                   "hang; service returns to normal right after.",
        architecture=ArchitectureType.CLIENT_SERVER,
        fault_type=FaultType.RESOURCE_EXHAUSTION,
        tags=["overload", "cpu", "connections", "timeout"],
        experiment_factory=_single("server-cpu-overload", "Server CPU starvation under concurrent connections",
                                   "server", lambda: ResourceFaultSpec(fault_type=FaultType.RESOURCE_EXHAUSTION,
                                                                       duration="60s", cpu_percent=95)),
    ),

    CatalogEntry(
        name="Network latency between client and server tiers",
        description="Add 500ms latency to client→server path — validates client timeout config.",
        hypothesis="Clients wait up to their configured timeout, then fail or retry; none waits forever.",
        architecture=ArchitectureType.CLIENT_SERVER,
        fault_type=FaultType.NETWORK_LATENCY,
        tags=["latency", "client-timeout"],
        experiment_factory=_single("client-server-latency", "500ms latency on client-to-server network path",
                                   "server", lambda: NetworkFaultSpec(fault_type=FaultType.NETWORK_LATENCY,
                                                                      duration="60s", latency="500ms",
                                                                      jitter="50ms")),
    ),

    # -----------------------------------------------------------------------
    # SERVERLESS × PROCESS / RESOURCE
    # -----------------------------------------------------------------------

    CatalogEntry(
        name="Function cold start timeout under concurrent invocations",
        description=(
            "Simulate cold start delay by injecting latency on downstream "
            "initialisation dependencies — validates timeout and retry config."
        ),
        hypothesis="Invocations that hit the slow dependency time out and retry within the function's limit; "
                   "warm invocations are unaffected.",
        architecture=ArchitectureType.SERVERLESS,
        fault_type=FaultType.NETWORK_LATENCY,
        tags=["cold-start", "concurrency", "timeout"],
        experiment_factory=_single("cold-start-timeout", "Cold start simulation via downstream latency injection",
                                   "init-dependency", lambda: NetworkFaultSpec(
                                       fault_type=FaultType.NETWORK_LATENCY, duration="60s", latency="3000ms")),
    ),
]


# ---------------------------------------------------------------------------
# ScenarioCatalog class
# ---------------------------------------------------------------------------


class ScenarioCatalog:
    def __init__(self, promoted_store: Any = None) -> None:
        self._entries = _CATALOG_ENTRIES
        self._promoted_store = promoted_store

    def _promoted(self, architecture: ArchitectureType) -> list[CatalogEntry]:
        """Load HITL-promoted entries for an architecture. Never raises."""
        # Lazy import keeps the dependency one-directional (promoted_store imports
        # CatalogEntry from this module).
        if self._promoted_store is None:
            from chaosgen.advisor import promoted_store as ps
            store = ps.get_default_store()
        else:
            store = self._promoted_store
        return store.load_safe(architecture)

    def get(
        self,
        architecture: ArchitectureType,
        fault_type: FaultType | None = None,
    ) -> list[CatalogEntry]:
        """Return entries matching the given architecture and optional fault type."""
        results = [e for e in self._entries if e.architecture == architecture]
        results += self._promoted(architecture)
        if fault_type is not None:
            results = [e for e in results if e.fault_type == fault_type]
        return results

    def get_all(self, architecture: ArchitectureType) -> list[CatalogEntry]:
        return self.get(architecture)

    def get_by_tags(self, *tags: str) -> list[CatalogEntry]:
        """Return entries that have ALL of the specified tags."""
        tag_set = set(tags)
        return [e for e in self._entries if tag_set.issubset(set(e.tags))]

    def iter_all(self) -> list[CatalogEntry]:
        """Builtin + promoted across all architectures (GUI catalog browser)."""
        # --- START MODIFICATION ---
        results = list(self._entries)
        for arch in ArchitectureType:
            results.extend(self._promoted(arch))
        return results
        # --- END MODIFICATION ---

    def search(self, query: str) -> list[CatalogEntry]:
        """Case-insensitive substring search across name, description, and tags."""
        q = query.lower()
        # MODIFIED: include promoted entries (CRUD / Unknown→Known loop)
        return [
            e for e in self.iter_all()
            if q in e.name.lower()
            or q in e.description.lower()
            or any(q in tag for tag in e.tags)
        ]

    def all_architectures(self) -> list[ArchitectureType]:
        return sorted({e.architecture for e in self._entries}, key=lambda x: x.value)

    def __len__(self) -> int:
        return len(self._entries)
