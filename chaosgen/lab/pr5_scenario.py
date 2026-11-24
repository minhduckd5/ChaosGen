"""PR5 offline scenario: StressChaos CPU on boutique cartservice (emit/capability).

Live measured impact is **out of scope** for this offline slice — see
``architecture/phase2/pr5-offline-scenario.md``.
"""

from __future__ import annotations

import re
import tarfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Mapping, Optional

import yaml

from chaosgen.lab.pr4_scenario import PinnedEndpoint

_DEFAULT_NAMESPACE = "default"
_DEFAULT_APP_LABEL = "cartservice"
_REPO_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_CHART_TGZ = (
    _REPO_ROOT / "tests" / "fixtures" / "helm" / "official" / "chaos-mesh-2.6.3.tgz"
)
_STRESS_CRD_MEMBER = "chaos-mesh/crds/chaos-mesh.org_stresschaos.yaml"
_DURATION_RE = re.compile(r"^(\d+)(s|m|h)$")
_ALLOWED_KINDS = frozenset({"StressChaos"})
# PR5 offline contract: pin via selector.pods + mode=all only (no mode=one lottery).
_ALLOWED_MODES = frozenset({"all"})
_STRESS_MODES_CHART = frozenset(
    {"one", "all", "fixed", "fixed-percent", "random-max-percent"}
)


@dataclass(frozen=True)
class Pr5FaultSpec:
    kind: str = "StressChaos"
    cpu_workers: Optional[int] = 1
    cpu_load: Optional[int] = 80
    memory_workers: Optional[int] = None
    memory_size: Optional[str] = None
    duration: str = "120s"
    duration_s: float = 120.0
    mode: str = "all"
    name: str = "aio-pr5-cartservice-cpu-stress"


@dataclass(frozen=True)
class Pr5ProbeSpec:
    protocol: str = "prometheus_cpu_primary"
    note: str = (
        "Option A: fault 120s; windows 90s; recovery_lag 150s; "
        "freshness=timestamp(counter); primary=CPU cores."
    )
    prometheus_url_hint: str = "http://10.50.1.220:9090"
    scrape_interval_s: float = 30.0
    rate_window_s: float = 120.0
    recovery_lag_s: float = 150.0
    cpu_limit_cores: float = 0.3
    impact_min_delta_cores: float = 0.05
    recovery_max_delta_cores: float = 0.02
    min_samples_per_window: int = 4
    min_fresh_samples: int = 3
    max_error_poll_ratio: float = 0.50
    sample_interval_s: float = 10.0
    window_baseline_s: float = 90.0
    window_during_s: float = 90.0
    window_recovery_s: float = 90.0
    request_timeout_s: float = 10.0
    # During needs full 90s window; do not stretch fault if short.
    min_fault_remaining_at_during_start_s: float = 90.0


@dataclass(frozen=True)
class Pr5TargetSpec:
    namespace: str = _DEFAULT_NAMESPACE
    workload: str = _DEFAULT_APP_LABEL
    label_selectors: Mapping[str, str] = field(
        default_factory=lambda: {"app": _DEFAULT_APP_LABEL}
    )
    endpoint_policy: str = "pin_pod_before_baseline_then_verify_mesh_selected"
    require_ready_replicas: int = 1
    why_measure_matches_inject: str = (
        "Resolve a single ready cartservice pod (UID+IP) and pin it before baseline. "
        "StressChaos selector.pods targets that pod name (mode=all). "
        "Offline slice proves emit + capability only."
    )


@dataclass(frozen=True)
class Pr5ScenarioSpec:
    scenario_id: str = "pr5-stresschaos-cartservice-cpu-v1"
    title: str = "Boutique cartservice StressChaos CPU stress (offline contract)"
    target: Pr5TargetSpec = field(default_factory=Pr5TargetSpec)
    fault: Pr5FaultSpec = field(default_factory=Pr5FaultSpec)
    probe: Pr5ProbeSpec = field(default_factory=Pr5ProbeSpec)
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


def parse_duration_seconds(duration: str) -> float:
    match = _DURATION_RE.match(str(duration).strip())
    if not match:
        raise ValueError(
            f"invalid duration {duration!r}; expected Ns/Nm/Nh (e.g. '60s')"
        )
    value, unit = int(match.group(1)), match.group(2)
    return float(value * {"s": 1, "m": 60, "h": 3600}[unit])


def validate_pr5_fault(fault: Pr5FaultSpec) -> None:
    """Refuse invalid or out-of-contract PR5 fault configuration (no silent coerce)."""
    if fault.kind not in _ALLOWED_KINDS:
        raise ValueError(
            f"PR5 only supports kind in {sorted(_ALLOWED_KINDS)}, got {fault.kind!r}"
        )
    if fault.mode not in _ALLOWED_MODES:
        raise ValueError(
            f"PR5 only supports mode={sorted(_ALLOWED_MODES)} with pinned pods, "
            f"got {fault.mode!r}"
        )
    if fault.mode not in _STRESS_MODES_CHART:
        raise ValueError(f"mode {fault.mode!r} not in Chaos Mesh StressChaos enum")

    parsed_s = parse_duration_seconds(fault.duration)
    if abs(parsed_s - float(fault.duration_s)) > 1e-6:
        raise ValueError(
            f"duration {fault.duration!r} ({parsed_s}s) inconsistent with "
            f"duration_s={fault.duration_s}"
        )

    has_cpu = fault.cpu_workers is not None or fault.cpu_load is not None
    has_mem = bool(fault.memory_size) or fault.memory_workers is not None
    if has_cpu:
        if fault.cpu_workers is None or fault.cpu_load is None:
            raise ValueError("cpu stress requires both cpu_workers and cpu_load")
        if not (1 <= int(fault.cpu_workers) <= 8192):
            raise ValueError(
                f"cpu_workers must be 1..8192 (stress-ng max), got {fault.cpu_workers}"
            )
        if not (0 <= int(fault.cpu_load) <= 100):
            raise ValueError(f"cpu_load must be 0..100, got {fault.cpu_load}")
    if has_mem:
        if not fault.memory_size or not str(fault.memory_size).strip():
            raise ValueError("memory stress requires memory_size")
        workers = int(fault.memory_workers if fault.memory_workers is not None else 1)
        if not (1 <= workers <= 8192):
            raise ValueError(f"memory_workers must be 1..8192, got {workers}")
    if not has_cpu and not has_mem:
        raise ValueError("StressChaos requires cpu and/or memory stressors")


def validate_stresschaos_doc_against_chart_2_6_3(
    doc: Mapping[str, Any],
    *,
    chart_tgz: Path | str | None = None,
) -> None:
    """Structural offline check vs Chaos Mesh 2.6.3 StressChaos CRD (vendored chart).

    Confirms CRD presence in the pinned tgz and that the emitted document satisfies
    required fields from that schema (mode, selector, stressors.*.workers).
    """
    tgz = Path(chart_tgz) if chart_tgz else _DEFAULT_CHART_TGZ
    if not tgz.is_file():
        raise FileNotFoundError(f"pinned Chaos Mesh chart missing: {tgz}")
    with tarfile.open(tgz, "r:gz") as tf:
        try:
            member = tf.getmember(_STRESS_CRD_MEMBER)
        except KeyError as exc:
            raise AssertionError(
                f"StressChaos CRD missing from chart {tgz.name}: {_STRESS_CRD_MEMBER}"
            ) from exc
        extracted = tf.extractfile(member)
        if extracted is None:
            raise AssertionError("failed to read StressChaos CRD from chart")
        crd_text = extracted.read().decode("utf-8")
    if "kind: CustomResourceDefinition" not in crd_text:
        raise AssertionError("chart member is not a CRD")
    if "stresschaos.chaos-mesh.org" not in crd_text.lower():
        raise AssertionError("CRD name mismatch for StressChaos")

    if doc.get("apiVersion") != "chaos-mesh.org/v1alpha1":
        raise AssertionError(f"apiVersion must be chaos-mesh.org/v1alpha1, got {doc.get('apiVersion')!r}")
    if doc.get("kind") != "StressChaos":
        raise AssertionError(f"kind must be StressChaos, got {doc.get('kind')!r}")
    spec = doc.get("spec")
    if not isinstance(spec, dict):
        raise AssertionError("spec object required")
    mode = spec.get("mode")
    if mode not in _STRESS_MODES_CHART:
        raise AssertionError(f"spec.mode {mode!r} not in chart enum {_STRESS_MODES_CHART}")
    selector = spec.get("selector")
    if not isinstance(selector, dict) or not selector:
        raise AssertionError("spec.selector required by StressChaos CRD")
    stressors = spec.get("stressors")
    if not isinstance(stressors, dict) or not stressors:
        raise AssertionError("spec.stressors must be a non-empty object")
    cpu = stressors.get("cpu")
    mem = stressors.get("memory")
    if cpu is None and mem is None:
        raise AssertionError("stressors must include cpu and/or memory")
    if cpu is not None:
        if not isinstance(cpu, dict) or "workers" not in cpu:
            raise AssertionError("stressors.cpu.workers required by CRD")
        workers = int(cpu["workers"])
        if not (1 <= workers <= 8192):
            raise AssertionError(f"cpu.workers out of range: {workers}")
        if "load" in cpu:
            load = int(cpu["load"])
            if not (0 <= load <= 100):
                raise AssertionError(f"cpu.load out of range: {load}")
    if mem is not None:
        if not isinstance(mem, dict) or "workers" not in mem:
            raise AssertionError("stressors.memory.workers required by CRD")
        workers = int(mem["workers"])
        if not (1 <= workers <= 8192):
            raise AssertionError(f"memory.workers out of range: {workers}")
    duration = spec.get("duration")
    if duration is not None:
        parse_duration_seconds(str(duration))


def default_pr5_scenario() -> Pr5ScenarioSpec:
    spec = Pr5ScenarioSpec()
    validate_pr5_fault(spec.fault)
    return spec


def load_pr5_scenario(path: Path | str | None = None) -> Pr5ScenarioSpec:
    if path is None:
        return default_pr5_scenario()
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError("PR5 scenario YAML must be a mapping")
    target_raw = dict(raw.get("target") or {})
    fault_raw = dict(raw.get("fault") or {})
    probe_raw = dict(raw.get("probe") or {})
    target = Pr5TargetSpec(
        namespace=str(target_raw.get("namespace", _DEFAULT_NAMESPACE)),
        workload=str(target_raw.get("workload", _DEFAULT_APP_LABEL)),
        label_selectors=dict(
            target_raw.get("label_selectors") or {"app": _DEFAULT_APP_LABEL}
        ),
        endpoint_policy=str(
            target_raw.get("endpoint_policy", Pr5TargetSpec().endpoint_policy)
        ),
        require_ready_replicas=int(
            target_raw.get("require_ready_replicas", Pr5TargetSpec().require_ready_replicas)
        ),
        why_measure_matches_inject=str(
            target_raw.get(
                "why_measure_matches_inject",
                Pr5TargetSpec().why_measure_matches_inject,
            )
        ),
    )
    fault_keys = (
        "kind",
        "cpu_workers",
        "cpu_load",
        "memory_workers",
        "memory_size",
        "duration",
        "duration_s",
        "mode",
        "name",
    )
    fault = Pr5FaultSpec(**{k: fault_raw[k] for k in fault_keys if k in fault_raw})
    validate_pr5_fault(fault)
    probe_keys = (
        "protocol",
        "note",
        "prometheus_url_hint",
        "scrape_interval_s",
        "rate_window_s",
        "recovery_lag_s",
        "cpu_limit_cores",
        "impact_min_delta_cores",
        "recovery_max_delta_cores",
        "min_samples_per_window",
        "min_fresh_samples",
        "max_error_poll_ratio",
        "sample_interval_s",
        "window_baseline_s",
        "window_during_s",
        "window_recovery_s",
        "request_timeout_s",
        "min_fault_remaining_at_during_start_s",
    )
    # Map YAML draft_* aliases if present
    if "draft_impact_min_delta_cores" in probe_raw and "impact_min_delta_cores" not in probe_raw:
        probe_raw = dict(probe_raw)
        probe_raw["impact_min_delta_cores"] = probe_raw["draft_impact_min_delta_cores"]
    if "draft_recovery_max_delta_cores" in probe_raw and "recovery_max_delta_cores" not in probe_raw:
        probe_raw = dict(probe_raw)
        probe_raw["recovery_max_delta_cores"] = probe_raw["draft_recovery_max_delta_cores"]
    probe = Pr5ProbeSpec(
        **{k: probe_raw[k] for k in probe_keys if k in probe_raw}
    )
    flow = raw.get("flow")
    return Pr5ScenarioSpec(
        scenario_id=str(raw.get("scenario_id", Pr5ScenarioSpec().scenario_id)),
        title=str(raw.get("title", Pr5ScenarioSpec().title)),
        target=target,
        fault=fault,
        probe=probe,
        flow=tuple(flow) if flow else Pr5ScenarioSpec().flow,
        end_lab_separate=bool(raw.get("end_lab_separate", True)),
    )


def stresschaos_manifest(
    spec: Pr5ScenarioSpec | None = None,
    *,
    pinned: Optional[PinnedEndpoint] = None,
    demo_pin: bool = False,
) -> dict[str, Any]:
    """Emit StressChaos scoped to the pre-baseline pinned pod."""
    spec = spec or default_pr5_scenario()
    validate_pr5_fault(spec.fault)
    if pinned is None:
        raise ValueError(
            "stresschaos_manifest requires pinned=PinnedEndpoint "
            "(resolve pod UID/IP before baseline)"
        )
    if spec.fault.mode != "all":
        raise ValueError(
            f"emitter refuses mode={spec.fault.mode!r}; PR5 contract is mode=all"
        )
    ns = spec.target.namespace
    stressors: dict[str, Any] = {}
    if spec.fault.cpu_workers is not None and spec.fault.cpu_load is not None:
        stressors["cpu"] = {
            "workers": int(spec.fault.cpu_workers),
            "load": int(spec.fault.cpu_load),
        }
    if spec.fault.memory_size:
        stressors["memory"] = {
            "workers": int(
                spec.fault.memory_workers
                if spec.fault.memory_workers is not None
                else 1
            ),
            "size": str(spec.fault.memory_size),
        }
    if not stressors:
        raise ValueError("StressChaos requires cpu and/or memory stressors")
    annotations = {
        "chaosgen.io/pinned-pod-ip": pinned.pod_ip,
        "chaosgen.io/pinned-pod-name": pinned.pod_name,
    }
    if demo_pin:
        annotations["chaosgen.io/demo-pin"] = "true"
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
            "annotations": annotations,
        },
        "spec": {
            "mode": "all",
            "selector": {
                "namespaces": [ns],
                "pods": {ns: [pinned.pod_name]},
            },
            "stressors": stressors,
            "duration": spec.fault.duration,
        },
    }
