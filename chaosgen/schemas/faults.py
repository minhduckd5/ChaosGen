from enum import Enum
from typing import Annotated, Dict, Any, Literal, Optional, List
from pydantic import BaseModel, Field, PrivateAttr, validator, model_validator, field_validator, SerializeAsAny

class FaultType(str, Enum):
    NETWORK_LATENCY = "network_latency"
    PACKET_LOSS = "packet_loss"
    PROCESS_KILL = "process_kill"
    RESOURCE_EXHAUSTION = "resource_exhaustion"
    NODE_FAILURE = "node_failure"
    SERVICE_FAILURE = "service_failure"
    POD_FAILURE = "pod_failure"
    PACKET_CORRUPT = "packet_corrupt"
    PACKET_DUPLICATE = "packet_duplicate"
    BANDWIDTH_LIMIT = "bandwidth_limit"
    NETWORK_PARTITION = "network_partition"
    CONTAINER_KILL = "container_kill"

class TargetType(str, Enum):
    CONTAINER = "container"
    POD = "pod"
    NODE = "node"
    PROCESS = "process"
    SERVICE = "service"

class TargetSpec(BaseModel):
    """Specification of the target for the fault injection."""
    type: TargetType
    name: str = Field(..., description="Name of the target (service name, pod label, etc.)")
    namespace: Optional[str] = Field(None, description="Namespace/Group for the target")
    selector: Optional[Dict[str, str]] = Field(None, description="Key-value pairs for selecting targets")

class FaultSpec(BaseModel):
    """Base specification for all faults."""
    fault_type: FaultType
    duration: str = Field("30s", description="Duration of the fault (e.g., 30s, 1m)")
    delay: Optional[str] = Field(None, description="Delay before injection")

class NetworkFaultSpec(FaultSpec):
    """Specification for network-related faults."""
    latency: Optional[str] = Field(None, description="Latency to inject (e.g., 100ms)")
    jitter: Optional[str] = Field(None, description="Jitter for latency")
    loss_percentage: Optional[float] = Field(None, description="Packet loss percentage")
    corrupt_percentage: Optional[float] = Field(None, gt=0, le=100, description="Share of packets corrupted")
    duplicate_percentage: Optional[float] = Field(None, gt=0, le=100, description="Share of packets duplicated")
    rate: Optional[str] = Field(None, pattern=r"^[1-9][0-9]{0,5}(kbps|mbps|gbps)$",
                                description="Bandwidth limit, for example 1mbps")
    partition_target: Optional[str] = Field(None, pattern=r"^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$",
                                            description="The service cut off from the target (same namespace)")
    direction: Optional[Literal["to", "from", "both"]] = Field(None, description="Partition direction")
    interface: str = Field("eth0", description="Network interface to target")

class ResourceFaultSpec(FaultSpec):
    """Specification for resource exhaustion faults."""
    cpu_percent: Optional[int] = Field(None, ge=0, le=100, description="CPU usage percentage")
    cpu_cores: Optional[float] = Field(None, gt=0, allow_inf_nan=False, strict=True,
                                     description="Absolute CPU dose; requires compatible executor")
    memory_percent: Optional[int] = Field(None, ge=0, le=100, description="Memory usage percentage")
    memory_bytes: Optional[str] = Field(None, description="Absolute memory to consume")

    @model_validator(mode="after")
    def exclusive_cpu_units(self):
        if self.cpu_cores is not None and self.cpu_percent is not None:
            raise ValueError("Absolute CPU dose and CPU percentage are mutually exclusive")
        return self

def unsupported_dose_reason(fault: Any) -> Optional[str]:
    percent = getattr(fault, "memory_percent", None) is not None
    if percent or str(getattr(fault, "memory_bytes", None) or "").strip().endswith("%"):
        return ("Percent-based memory stress is disabled: Chaos Mesh sizes it from total available memory, "
                "not the pod limit.")
    return None


class ProcessFaultSpec(FaultSpec):
    """Specification for process-level faults."""
    signal: str = Field("SIGKILL", description="Signal to send to the process")
    repeat_every: Optional[str] = Field(None, pattern=r"^[1-9][0-9]{0,2}s$",
                                        description="Kill again every N seconds of the window (pod and container kill)")
    grace_period: int = Field(0, description="Grace period before force kill")
    container_names: Optional[List[Annotated[str, Field(pattern=r"^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$")]]] = Field(
        None, min_length=1, max_length=5, description="Containers to kill (container kill only)")

def scenario_content_id(experiment) -> str:
    """Bind approval to fault parameters and target, independent of readiness probes."""
    import hashlib
    import json
    content = experiment.model_dump(mode="json", exclude={"readiness_state", "readiness_reasons", "pinned_infra_id"})
    # Preserve subtype parameters that Pydantic's base FaultSpec serialization omits.
    content["faults"] = [fault.model_dump(mode="json") for fault in experiment.faults]
    return hashlib.sha256(json.dumps(content, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class ChaosExperiment(BaseModel):
    """Complete definition of a chaos experiment."""
    name: str
    # MODIFIED: Compiler proof is retained for preflight and audit consumers.
    target_snapshot: Optional[Dict[str, Any]] = None
    compile_revision: Optional[str] = None
    description: Optional[str] = None
    target: TargetSpec
    faults: List[SerializeAsAny[FaultSpec]]
    steady_state_check: Optional[Dict[str, Any]] = Field(None, description="Steady state hypothesis definition")
    rollback: bool = Field(True, description="Whether to rollback automatically")
    # Server-owned queue state (origin, approved content id). Never read from or written to payloads.
    _queue: Dict[str, Any] = PrivateAttr(default_factory=dict)

    @field_validator("faults", mode="before")
    @classmethod
    def restore_fault_units(cls, faults):
        if not isinstance(faults, (list, tuple)):
            return faults
        restored = []
        for fault in faults:
            if isinstance(fault, dict):
                kind = FaultType(fault.get("fault_type"))
                if "cpu_cores" in fault and fault["cpu_cores"] is not None and kind != FaultType.RESOURCE_EXHAUSTION:
                    raise ValueError("Absolute CPU dose requires a resource fault")
                fault_class = {
                    FaultType.RESOURCE_EXHAUSTION: ResourceFaultSpec,
                    FaultType.NETWORK_LATENCY: NetworkFaultSpec,
                    FaultType.PACKET_LOSS: NetworkFaultSpec,
                    FaultType.PACKET_CORRUPT: NetworkFaultSpec,
                    FaultType.PACKET_DUPLICATE: NetworkFaultSpec,
                    FaultType.BANDWIDTH_LIMIT: NetworkFaultSpec,
                    FaultType.NETWORK_PARTITION: NetworkFaultSpec,
                    FaultType.PROCESS_KILL: ProcessFaultSpec,
                    FaultType.SERVICE_FAILURE: ProcessFaultSpec,
                    FaultType.POD_FAILURE: ProcessFaultSpec,
                    FaultType.CONTAINER_KILL: ProcessFaultSpec,
                }.get(kind, FaultSpec)
                fault = fault_class.model_validate(fault)
            restored.append(fault)
        return restored
    # --- START MODIFICATION ---
    # MS-Q0: Connect profile pin at stage time (G2=A honesty).
    pinned_infra_id: Optional[str] = Field(
        None,
        description="infra_id of Active Connect profile when queued; approve must match",
    )
    # Lab Mesh PR2: Arm gate — ready | requires_setup | missing_adapter | insufficient_permissions
    readiness_state: Optional[str] = Field(
        None,
        description="Inject readiness; Arm only when ready",
    )
    readiness_reasons: List[str] = Field(
        default_factory=list,
        description="Human-readable readiness blockers",
    )
    # --- END MODIFICATION ---





