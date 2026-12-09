import logging
import re
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

from jinja2 import Environment, FileSystemLoader, TemplateNotFound

from chaosgen.ucal.workload_selector import label_selector
from chaosgen.schemas.faults import (
    ChaosExperiment,
    FaultSpec,
    FaultType,
    NetworkFaultSpec,
    ProcessFaultSpec,
    ResourceFaultSpec,
    TargetType,
    unsupported_dose_reason,
)

logger = logging.getLogger(__name__)

TEMPLATE_DIR = Path(__file__).parent / "templates"
# Kubernetes label grammar: an optional DNS-subdomain prefix, a name, and a value of at most 63 characters.
_LABEL_KEY = re.compile(r"([a-z0-9]([-a-z0-9.]{0,251}[a-z0-9])?/)?[A-Za-z0-9]([-A-Za-z0-9_.]{0,61}[A-Za-z0-9])?")
_LABEL_VALUE = re.compile(r"([A-Za-z0-9]([-A-Za-z0-9_.]{0,61}[A-Za-z0-9])?)?")
# The templates paste values as text, so these characters could add or replace YAML keys such as selector.
_YAML_BREAKOUT = re.compile(r'["\\\x00-\x1f\x7f\x85\u2028\u2029]')

LITMUS_TEMPLATE_MAP: Dict[FaultType, str] = {
    FaultType.PROCESS_KILL: "litmus_pod_delete.yaml.j2",
    FaultType.SERVICE_FAILURE: "litmus_pod_delete.yaml.j2",
    FaultType.NODE_FAILURE: "litmus_pod_delete.yaml.j2",
    FaultType.NETWORK_LATENCY: "litmus_network_chaos.yaml.j2",
    FaultType.PACKET_LOSS: "litmus_network_chaos.yaml.j2",
}

CHAOSMESH_TEMPLATE_MAP: Dict[FaultType, str] = {
    FaultType.PROCESS_KILL: "chaosmesh_pod_kill.yaml.j2",
    FaultType.SERVICE_FAILURE: "chaosmesh_pod_kill.yaml.j2",
    FaultType.NODE_FAILURE: "chaosmesh_pod_kill.yaml.j2",
    FaultType.NETWORK_LATENCY: "chaosmesh_network.yaml.j2",
    FaultType.PACKET_LOSS: "chaosmesh_network.yaml.j2",
    FaultType.PACKET_CORRUPT: "chaosmesh_network.yaml.j2",
    FaultType.PACKET_DUPLICATE: "chaosmesh_network.yaml.j2",
    FaultType.BANDWIDTH_LIMIT: "chaosmesh_network.yaml.j2",
    FaultType.NETWORK_PARTITION: "chaosmesh_network.yaml.j2",
    FaultType.POD_FAILURE: "chaosmesh_pod_kill.yaml.j2",
    FaultType.CONTAINER_KILL: "chaosmesh_pod_kill.yaml.j2",
    # --- START MODIFICATION ---
    # PR5: RESOURCE_EXHAUSTION → StressChaos
    FaultType.RESOURCE_EXHAUSTION: "chaosmesh_stress.yaml.j2",
    # --- END MODIFICATION ---
}

NETWORK_ACTION: Dict[FaultType, str] = {
    FaultType.NETWORK_LATENCY: "delay", FaultType.PACKET_LOSS: "loss", FaultType.PACKET_CORRUPT: "corrupt",
    FaultType.PACKET_DUPLICATE: "duplicate", FaultType.BANDWIDTH_LIMIT: "bandwidth",
    FaultType.NETWORK_PARTITION: "partition",
}

CHAOSMESH_KIND: Dict[FaultType, str] = {
    FaultType.PROCESS_KILL: "podchaos",
    FaultType.SERVICE_FAILURE: "podchaos",
    FaultType.NODE_FAILURE: "podchaos",
    FaultType.NETWORK_LATENCY: "networkchaos",
    FaultType.PACKET_LOSS: "networkchaos",
    FaultType.PACKET_CORRUPT: "networkchaos",
    FaultType.PACKET_DUPLICATE: "networkchaos",
    FaultType.BANDWIDTH_LIMIT: "networkchaos",
    FaultType.NETWORK_PARTITION: "networkchaos",
    FaultType.POD_FAILURE: "podchaos",
    FaultType.CONTAINER_KILL: "podchaos",
    # --- START MODIFICATION ---
    FaultType.RESOURCE_EXHAUSTION: "stresschaos",
    # --- END MODIFICATION ---
}


def _parse_duration_seconds(duration_str: str) -> int:
    """Convert '30s', '1m', '5m' to integer seconds."""
    match = re.match(r"^(\d+)(s|m|h)$", str(duration_str).strip())
    if not match:
        return 30
    value, unit = int(match.group(1)), match.group(2)
    multiplier = {"s": 1, "m": 60, "h": 3600}
    return value * multiplier.get(unit, 1)


def _require_duration(fault: FaultSpec, *, prefer_self_expiring: bool = True) -> str:
    duration = (fault.duration or "").strip()
    if prefer_self_expiring and not duration:
        raise ValueError(
            "prefer_self_expiring_chaos requires fault.duration "
            "(e.g. '30s') so Chaos Mesh can revoke without ChaosGen alive"
        )
    return duration or "30s"




def chaos_mesh_size(size: str) -> str:
    """Chaos Mesh reads byte sizes as KB/MB/GB or KiB/MiB/GiB; its webhook refuses the
    Kubernetes quantity form (256Mi) that operators type, so add the missing B."""
    match = re.fullmatch(r"(\d+)\s*([KMGT]i)", size)
    return f"{match.group(1)}{match.group(2)}B" if match else size

class ManifestWriter:
    """
    Renders ChaosExperiment objects into declarative YAML manifests
    for LitmusChaos and Chaos Mesh using Jinja2 templates.
    """

    def __init__(self, output_dir: str = "./generated_scenarios"):
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.jinja_env = Environment(
            loader=FileSystemLoader(str(TEMPLATE_DIR)),
            trim_blocks=True,
            lstrip_blocks=True,
        )

    def write_litmus(self, experiment: ChaosExperiment) -> Path:
        """Render a LitmusChaos ChaosEngine YAML manifest."""
        primary_fault = experiment.faults[0] if experiment.faults else None
        if not primary_fault:
            raise ValueError("Experiment has no faults to render.")

        template_name = LITMUS_TEMPLATE_MAP.get(primary_fault.fault_type)
        if not template_name:
            raise ValueError(f"No Litmus template for fault type: {primary_fault.fault_type}")

        context = self._build_template_context(experiment, primary_fault)
        return self._render_and_write(template_name, context, "litmus")

    def write_chaosmesh(self, experiment: ChaosExperiment) -> Path:
        """Render a Chaos Mesh YAML for the primary fault (compat)."""
        primary_fault = experiment.faults[0] if experiment.faults else None
        if not primary_fault:
            raise ValueError("Experiment has no faults to render.")
        return self.write_chaosmesh_fault(experiment, primary_fault)

    def write_chaosmesh_fault(
        self,
        experiment: ChaosExperiment,
        fault: FaultSpec,
        *,
        run_id: Optional[str] = None,
        label_key: str = "app",
        managed_by: str = "chaosgen",
        ephemeral: str = "true",
        prefer_self_expiring: bool = True,
        suffix: Optional[str] = None,
    ) -> Path:
        """Render one Chaos Mesh CR for a single fault with ownership labels."""
        template_name = CHAOSMESH_TEMPLATE_MAP.get(fault.fault_type)
        if not template_name:
            raise ValueError(f"No ChaosMesh template for fault type: {fault.fault_type}")

        duration = _require_duration(fault, prefer_self_expiring=prefer_self_expiring)
        fault_copy = fault.model_copy(update={"duration": duration})

        context = self._build_template_context(
            experiment,
            fault_copy,
            run_id=run_id or str(uuid.uuid4()),
            label_key=label_key,
            managed_by=managed_by,
            ephemeral=ephemeral,
        )
        # Unique name per fault when multi-fault
        fault_tag = fault.fault_type.value.replace("_", "-")
        base = re.sub(r"[^a-zA-Z0-9-]", "-", experiment.name.lower())[:40]
        context["experiment_name"] = f"{base}-{fault_tag}" + (f"-{suffix}" if suffix else "")
        context["experiment_label"] = re.sub(r"[^a-z0-9-]", "-", experiment.name.lower())[:63]

        return self._render_and_write(
            template_name,
            context,
            f"chaosmesh-{fault_tag}",
        )

    def chaos_kind_for(self, fault: FaultSpec) -> str:
        return CHAOSMESH_KIND.get(fault.fault_type, "podchaos")

    def _build_template_context(
        self,
        experiment: ChaosExperiment,
        fault: Any,
        *,
        run_id: Optional[str] = None,
        label_key: str = "app",
        managed_by: str = "chaosgen",
        ephemeral: str = "true",
    ) -> Dict[str, Any]:
        """Build the Jinja2 template context from experiment + fault."""
        if isinstance(fault, ResourceFaultSpec) and fault.cpu_cores is not None:
            raise ValueError("Absolute CPU dose cannot be rendered as percentage stress; lab-helper bridge required")
        # Prefer selector label value when present
        target_name = experiment.target.name
        if experiment.target.selector and label_key in experiment.target.selector:
            target_name = experiment.target.selector[label_key]
        label_selectors = label_selector(experiment.target.selector, label_key, target_name)
        for key, value in label_selectors.items():
            if not (_LABEL_KEY.fullmatch(str(key)) and _LABEL_VALUE.fullmatch(str(value))):
                raise ValueError(f"Selector label {key!r} is not a Kubernetes label")

        ctx: Dict[str, Any] = {
            "experiment_name": experiment.name,
            "target_name": target_name,
            "namespace": experiment.target.namespace or "default",
            "duration": fault.duration,
            "duration_seconds": _parse_duration_seconds(fault.duration),
            "label_key": label_key,
            "label_selectors": label_selectors,
            "managed_by": managed_by,
            "ephemeral": ephemeral,
            "run_id": run_id,
            "experiment_label": re.sub(r"[^a-z0-9-]", "-", experiment.name.lower())[:63],
        }

        if isinstance(fault, NetworkFaultSpec):
            ctx.update({
                "latency": fault.latency or "100ms",
                "latency_ms": int(re.sub(r"\D", "", fault.latency or "100") or "100"),
                "jitter": fault.jitter or "0ms",
                "jitter_ms": int(re.sub(r"\D", "", fault.jitter or "0") or "0"),
                "loss_percent": fault.loss_percentage or 10,
                "action": NETWORK_ACTION.get(fault.fault_type, "delay"),
                "interface": fault.interface,
                "corrupt_percent": fault.corrupt_percentage or 10,
                "duplicate_percent": fault.duplicate_percentage or 10,
                "rate": fault.rate or "1mbps",
            })
            if fault.fault_type == FaultType.NETWORK_PARTITION:
                if not fault.partition_target or fault.partition_target == target_name:
                    raise ValueError("network_partition needs another service as partition_target")
                ctx.update({"partition_target": fault.partition_target, "direction": fault.direction or "both"})
        elif isinstance(fault, ProcessFaultSpec):
            ctx.update({
                "force": "true" if fault.signal == "SIGKILL" else "false",
                "grace_period": fault.grace_period,
                "pod_action": {FaultType.POD_FAILURE: "pod-failure",
                               FaultType.CONTAINER_KILL: "container-kill"}.get(fault.fault_type, "pod-kill"),
            })
            if fault.fault_type == FaultType.CONTAINER_KILL:
                if not fault.container_names:
                    raise ValueError("container_kill needs container_names")
                ctx["container_names"] = list(fault.container_names)
        # --- START MODIFICATION ---
        # PR5: map ResourceFaultSpec → StressChaos stressors.
        elif isinstance(fault, ResourceFaultSpec):
            if unsupported_dose_reason(fault):
                raise ValueError(unsupported_dose_reason(fault))
            cpu = fault.cpu_percent
            if cpu is not None:
                ctx["stress_cpu_workers"] = 1
                ctx["stress_cpu_load"] = int(cpu)
            mem_size = chaos_mesh_size((fault.memory_bytes or "").strip()) or None
            if mem_size:
                ctx["stress_memory_workers"] = 1
                ctx["stress_memory_size"] = mem_size
            if "stress_cpu_workers" not in ctx and "stress_memory_size" not in ctx:
                # Default CPU stress so emit never produces empty stressors.
                ctx["stress_cpu_workers"] = 1
                ctx["stress_cpu_load"] = 80
        # --- END MODIFICATION ---

        # --- START MODIFICATION ---
        # PR4: pin NetworkChaos to a specific pod via selector.pods + mode=all.
        # Prefer explicit selector keys so SERVICE/deploy targets stay resolvable
        # for Arm readiness while inject still uses the pinned pod.
        # PR5: same pin path for StressChaos.
        sel = experiment.target.selector or {}
        pinned_name = (
            sel.get("pinned_pod")
            or sel.get("pod_name")
            or (experiment.target.name if experiment.target.type == TargetType.POD else None)
        )
        if pinned_name:
            ctx["pinned_pod_name"] = pinned_name
            ctx["pinned_pod_uid"] = sel.get("pod_uid") or sel.get("uid")
            ctx["pinned_pod_ip"] = sel.get("pod_ip") or sel.get("ip")
            ctx["mode"] = "all"
            if isinstance(fault, NetworkFaultSpec):
                ctx.setdefault("direction", "to")
        # --- END MODIFICATION ---

        return ctx

    def _render_and_write(
        self, template_name: str, context: Dict[str, Any], prefix: str
    ) -> Path:
        """Render template and write to output directory."""
        for key, value in context.items():
            if isinstance(value, str) and _YAML_BREAKOUT.search(value):
                raise ValueError(f"Unsafe characters in manifest value {key!r}")
        try:
            template = self.jinja_env.get_template(template_name)
        except TemplateNotFound:
            raise FileNotFoundError(f"Template not found: {template_name}")

        rendered = template.render(**context)
        safe_name = re.sub(r"[^a-zA-Z0-9_-]", "-", context["experiment_name"])
        filename = f"{prefix}_{safe_name}.yaml"
        output_path = self.output_dir / filename
        output_path.write_text(rendered, encoding="utf-8")
        logger.info("Manifest written: %s", output_path)
        return output_path
