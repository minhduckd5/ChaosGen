"""PR4 offline scenario: frozen NetworkChaos latency on boutique cartservice.

cartservice exposes **gRPC only** (port 7070, ``hipstershop.CartService``).
HTTP probes against cartservice are invalid for this milestone.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Mapping, Optional

import yaml

# Default boutique Online Boutique layout (microservices-demo).
_DEFAULT_NAMESPACE = "default"
_DEFAULT_APP_LABEL = "cartservice"
_REPO_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_PROTO = _REPO_ROOT / "architecture" / "phase2" / "pr4-cart.proto"


@dataclass(frozen=True)
class Pr4FaultSpec:
    kind: str = "NetworkChaos"
    action: str = "delay"
    latency: str = "200ms"
    jitter: str = "0ms"
    correlation: str = "0"
    duration: str = "60s"
    duration_s: float = 60.0
    mode: str = "all"  # with selector.pods listing exactly the pinned pod
    direction: str = "to"
    name: str = "aio-pr4-cartservice-latency"
    destination_scoped: bool = False


@dataclass(frozen=True)
class Pr4ProbeSpec:
    """Measurement path — must hit the same pinned pod across all three windows."""

    protocol: str = "grpc"
    grpc_service: str = "hipstershop.CartService"
    grpc_method: str = "GetCart"
    grpc_request_json: str = '{"user_id":"chaosgen-pr4-probe"}'
    service_host: str = "cartservice.default.svc.cluster.local"
    service_port: int = 7070
    tls_mode: str = "plaintext"
    proto_path: str = str(_DEFAULT_PROTO)
    prefer_server_reflection: bool = False
    metric: str = "mean_rtt_ms"
    min_samples_per_window: int = 20
    sample_interval_s: float = 0.5
    request_timeout_s: float = 5.0
    window_baseline_s: float = 30.0
    window_during_s: float = 30.0
    window_recovery_s: float = 30.0
    impact_min_delta_ms: float = 100.0
    recovery_max_delta_ms: float = 50.0
    max_error_rate: float = 0.10
    min_fault_remaining_at_during_start_s: float = 35.0


@dataclass(frozen=True)
class Pr4TargetSpec:
    namespace: str = _DEFAULT_NAMESPACE
    workload: str = _DEFAULT_APP_LABEL
    label_selectors: Mapping[str, str] = field(
        default_factory=lambda: {"app": _DEFAULT_APP_LABEL}
    )
    endpoint_policy: str = "pin_pod_before_baseline_then_verify_mesh_selected"
    require_ready_replicas: int = 1
    why_measure_matches_inject: str = (
        "Resolve a single ready cartservice pod (UID+IP) and pin it before baseline. "
        "NetworkChaos selector.pods targets that pod name (not mode=one lottery). "
        "Probe GetCart on pinned pod IP:7070 for baseline/during/recovery. "
        "After inject, Mesh-selected pod must equal the pre-baseline pin; mismatch → "
        "inconclusive. readyReplicas==1 is a precondition only, not a substitute for "
        "UID/IP pin + post-inject verification. "
        "direction=to delays ALL egress from that pod (no externalTargets — not Redis-only)."
    )


@dataclass(frozen=True)
class PinnedEndpoint:
    """Stable probe+inject target for one run — UID/IP must not change across phases.

    ``probe_host`` is dial-only (e.g. 127.0.0.1 via port-forward). It must never
    replace ``pod_ip`` in pin identity, NetworkChaos annotations, or Mesh match.
    """

    pod_name: str
    pod_uid: str
    pod_ip: str
    port: int = 7070
    # MODIFIED: optional dial host; identity remains pod_ip
    probe_host: Optional[str] = None

    def host_port(self) -> str:
        host = (self.probe_host or "").strip() or self.pod_ip
        return f"{host}:{self.port}"

    def identity(self) -> dict[str, Any]:
        return {
            "pod_name": self.pod_name,
            "pod_uid": self.pod_uid,
            "pod_ip": self.pod_ip,
            "port": self.port,
        }


@dataclass(frozen=True)
class Pr4ScenarioSpec:
    scenario_id: str = "pr4-network-latency-cartservice-v1"
    title: str = "Boutique cartservice NetworkChaos delay with gRPC GetCart RTT"
    target: Pr4TargetSpec = field(default_factory=Pr4TargetSpec)
    fault: Pr4FaultSpec = field(default_factory=Pr4FaultSpec)
    probe: Pr4ProbeSpec = field(default_factory=Pr4ProbeSpec)
    flow: tuple[str, ...] = (
        "prepare_mesh",
        "resolve_and_pin_pod",
        "measure_baseline",
        "hitl_arm",
        "hitl_approve",
        "inject",
        "await_injected_verify_pin",
        "measure_during",
        "cleanup",
        "await_cleanup_verified",
        "measure_recovery",
        "evaluate",
    )
    end_lab_separate: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def service_endpoint(self) -> str:
        return f"{self.probe.service_host}:{self.probe.service_port}"

    def probe_endpoint(self, pinned: Optional[PinnedEndpoint] = None) -> str:
        if pinned is not None:
            return pinned.host_port()
        return self.service_endpoint()

    def grpc_full_method(self) -> str:
        return f"{self.probe.grpc_service}/{self.probe.grpc_method}"


def default_pr4_scenario() -> Pr4ScenarioSpec:
    return Pr4ScenarioSpec()


def load_pr4_scenario(path: Path | str | None = None) -> Pr4ScenarioSpec:
    if path is None:
        return default_pr4_scenario()
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError("PR4 scenario YAML must be a mapping")
    target_raw = dict(raw.get("target") or {})
    fault_raw = dict(raw.get("fault") or {})
    probe_raw = dict(raw.get("probe") or {})
    target = Pr4TargetSpec(
        namespace=str(target_raw.get("namespace", _DEFAULT_NAMESPACE)),
        workload=str(target_raw.get("workload", _DEFAULT_APP_LABEL)),
        label_selectors=dict(
            target_raw.get("label_selectors") or {"app": _DEFAULT_APP_LABEL}
        ),
        endpoint_policy=str(
            target_raw.get("endpoint_policy", Pr4TargetSpec().endpoint_policy)
        ),
        require_ready_replicas=int(
            target_raw.get("require_ready_replicas", Pr4TargetSpec().require_ready_replicas)
        ),
        why_measure_matches_inject=str(
            target_raw.get(
                "why_measure_matches_inject",
                Pr4TargetSpec().why_measure_matches_inject,
            )
        ),
    )
    fault_keys = (
        "kind",
        "action",
        "latency",
        "jitter",
        "correlation",
        "duration",
        "duration_s",
        "mode",
        "direction",
        "name",
        "destination_scoped",
    )
    fault = Pr4FaultSpec(**{k: fault_raw[k] for k in fault_keys if k in fault_raw})
    probe_keys = (
        "protocol",
        "grpc_service",
        "grpc_method",
        "grpc_request_json",
        "service_host",
        "service_port",
        "tls_mode",
        "proto_path",
        "prefer_server_reflection",
        "metric",
        "min_samples_per_window",
        "sample_interval_s",
        "request_timeout_s",
        "window_baseline_s",
        "window_during_s",
        "window_recovery_s",
        "impact_min_delta_ms",
        "recovery_max_delta_ms",
        "max_error_rate",
        "min_fault_remaining_at_during_start_s",
    )
    probe = Pr4ProbeSpec(**{k: probe_raw[k] for k in probe_keys if k in probe_raw})
    if probe.protocol.lower() != "grpc":
        raise ValueError(
            f"PR4 cartservice probe protocol must be grpc, got {probe.protocol!r}"
        )
    if str(probe.tls_mode).lower() != "plaintext":
        raise ValueError(
            f"PR4 cartservice tls_mode must be plaintext for milestone-1, got {probe.tls_mode!r}"
        )
    flow = raw.get("flow")
    return Pr4ScenarioSpec(
        scenario_id=str(raw.get("scenario_id", "pr4-network-latency-cartservice-v1")),
        title=str(raw.get("title", Pr4ScenarioSpec().title)),
        target=target,
        fault=fault,
        probe=probe,
        flow=tuple(flow) if flow else Pr4ScenarioSpec().flow,
        end_lab_separate=bool(raw.get("end_lab_separate", True)),
    )


def networkchaos_manifest(
    spec: Pr4ScenarioSpec | None = None,
    *,
    pinned: Optional[PinnedEndpoint] = None,
) -> dict[str, Any]:
    """Emit NetworkChaos scoped to the **pre-baseline pinned pod**.

    Requires ``pinned``. Label-only + mode=one is refused (replica lottery).
    Blast radius: that pod's egress (direction=to) — not Redis-scoped.
    """
    spec = spec or default_pr4_scenario()
    if pinned is None:
        raise ValueError(
            "networkchaos_manifest requires pinned=PinnedEndpoint "
            "(resolve pod UID/IP before baseline)"
        )
    ns = spec.target.namespace
    return {
        "apiVersion": "chaos-mesh.org/v1alpha1",
        "kind": spec.fault.kind,
        "metadata": {
            "name": spec.fault.name,
            "namespace": ns,
            "labels": {
                "chaosgen.io/owned-by": "aio",
                "chaosgen.io/scenario": spec.scenario_id,
                "chaosgen.io/ephemeral": "true",
                "chaosgen.io/pinned-pod-uid": pinned.pod_uid,
            },
            "annotations": {
                "chaosgen.io/pinned-pod-ip": pinned.pod_ip,
                "chaosgen.io/pinned-pod-name": pinned.pod_name,
            },
        },
        "spec": {
            "action": spec.fault.action,
            "mode": "all",
            "direction": spec.fault.direction,
            "selector": {
                "namespaces": [ns],
                "pods": {ns: [pinned.pod_name]},
            },
            "delay": {
                "latency": spec.fault.latency,
                "jitter": spec.fault.jitter,
                "correlation": spec.fault.correlation,
            },
            "duration": spec.fault.duration,
        },
    }


def grpcurl_argv(
    spec: Pr4ScenarioSpec,
    *,
    pinned: PinnedEndpoint,
    grpcurl_bin: str = "grpcurl",
) -> list[str]:
    """Concrete grpcurl argv for the pinned pod (plaintext + vendored -proto)."""
    if str(spec.probe.tls_mode).lower() != "plaintext":
        raise ValueError("only plaintext grpcurl supported for PR4 cartservice")
    proto = Path(spec.probe.proto_path)
    argv = [grpcurl_bin, "-plaintext"]
    if spec.probe.prefer_server_reflection and not proto.is_file():
        argv.append("-use-reflection")
    else:
        if not proto.is_file():
            raise FileNotFoundError(
                f"PR4 proto missing: {proto} (required for grpcurl -proto)"
            )
        argv.extend(["-proto", str(proto)])
    argv.extend(
        [
            "-d",
            spec.probe.grpc_request_json,
            pinned.host_port(),
            spec.grpc_full_method(),
        ]
    )
    return argv
