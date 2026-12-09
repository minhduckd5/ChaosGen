"""Live End-lab binding from the Connect profile.

The API must not fall back to a mock fingerprint. Missing Helm, kubeconfig,
or context is an explicit unavailable binding: no ledger write and no uninstall.
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import json
import logging
import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

import yaml

from chaosgen.lab.chart_source import (
    EXPECTED_CHART_VERSION,
    ChartConfigError,
    verify_prepare_chart,
)
from chaosgen.lab.factory import build_mesh_lab_session
from chaosgen.lab.helm_adapter import HelmClusterBinding, HelmPin
from chaosgen.lab.mesh_session import (
    ClusterFingerprint,
    MeshLabSession,
    MeshSessionRecord,
    _OWNED_BY,
)

logger = logging.getLogger(__name__)

CommandRunner = Callable[[Sequence[str], float], "CommandResult"]

_WORKLOAD_KINDS = frozenset(
    {
        "Deployment",
        "DaemonSet",
        "StatefulSet",
        "Service",
        "ConfigMap",
        "Secret",
        "ServiceAccount",
        "Role",
        "RoleBinding",
        "Job",
        "CronJob",
        "Ingress",
        "MutatingWebhookConfiguration",
        "ValidatingWebhookConfiguration",
        "ClusterRole",
        "ClusterRoleBinding",
    }
)
_CLUSTER_SCOPED = frozenset(
    {
        "MutatingWebhookConfiguration",
        "ValidatingWebhookConfiguration",
        "ClusterRole",
        "ClusterRoleBinding",
        "CustomResourceDefinition",
    }
)
_ORCH_ACTIVE = frozenset(
    {"steady_state_check", "injecting", "verifying", "rollback"}
)
_NAMESPACE_DEFAULTS = frozenset(
    {
        ("ConfigMap", "kube-root-ca.crt"),
        ("ServiceAccount", "default"),
    }
)
_CLI_MARKERS = ("pr5_live", "pr4_live", "pr4_measure", "chaos run")


@dataclass
class CommandResult:
    returncode: int
    stdout: str = ""
    stderr: str = ""


@dataclass
class HelmResolution:
    path: Optional[str]
    searched: list[str] = field(default_factory=list)
    reason: Optional[str] = None


@dataclass
class BindingAssessment:
    available: bool
    reasons: list[str] = field(default_factory=list)
    helm_path: Optional[str] = None
    kubeconfig: Optional[str] = None
    context: Optional[str] = None
    profile_id: Optional[str] = None
    fingerprint_key: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "available": self.available,
            "reasons": list(self.reasons),
            "helm_path": self.helm_path,
            "kubeconfig": self.kubeconfig,
            "context": self.context,
            "profile_id": self.profile_id,
            "fingerprint_key": self.fingerprint_key,
        }


@dataclass(frozen=True)
class ResourceRef:
    kind: str
    name: str
    namespace: str = ""

    def key(self) -> tuple[str, str, str]:
        return (self.kind, self.namespace, self.name)


def subprocess_command(argv: Sequence[str], timeout: float) -> CommandResult:
    """Live process spawn. Tests inject a runner; this is not used by them."""
    proc = subprocess.run(
        list(argv),
        capture_output=True,
        text=True,
        timeout=timeout,
        shell=False,
        check=False,
    )
    return CommandResult(proc.returncode, proc.stdout or "", proc.stderr or "")


def resolve_helm_executable(
    *,
    environ: Optional[dict[str, str]] = None,
    which: Callable[[str], Optional[str]] = shutil.which,
    extra_paths: Optional[Sequence[str]] = None,
) -> HelmResolution:
    env = environ if environ is not None else os.environ
    searched: list[str] = []
    override = (env.get("CHAOSGEN_HELM_BIN") or "").strip()
    if override:
        searched.append(override)
        if Path(override).is_file():
            return HelmResolution(path=override, searched=searched)
        return HelmResolution(
            path=None,
            searched=searched,
            reason=f"CHAOSGEN_HELM_BIN is not a file: {override}",
        )
    found = which("helm")
    searched.append("PATH:helm")
    if found:
        return HelmResolution(path=found, searched=searched)
    candidates = list(extra_paths or _default_helm_candidates())
    for candidate in candidates:
        searched.append(candidate)
        if Path(candidate).is_file():
            return HelmResolution(path=candidate, searched=searched)
    return HelmResolution(
        path=None,
        searched=searched,
        reason="helm executable not found (PATH, CHAOSGEN_HELM_BIN, or known install paths)",
    )


def _default_helm_candidates() -> list[str]:
    local = os.environ.get("LOCALAPPDATA", "")
    program = os.environ.get("ProgramFiles", r"C:\Program Files")
    # Repo-local helm binary used by live Prepare.
    repo_helm = Path(__file__).resolve().parents[2] / "scratch" / "helm-tools" / "windows-amd64" / "helm.exe"
    return [
        str(repo_helm),
        str(Path(program) / "Helm" / "helm.exe"),
        str(Path(local) / "Microsoft" / "WinGet" / "Links" / "helm.exe") if local else "",
        r"C:\ProgramData\chocolatey\bin\helm.exe",
    ]


def decode_helm_release_secret(release_b64: str) -> dict[str, Any]:
    """Decode a Helm v3 release secret.

    Kubernetes JSON ``data.release`` is base64 of Helm's own base64(gzip(json))
    string. A raw gzip blob is accepted as well.
    """
    raw = base64.b64decode(release_b64)
    if raw[:2] != b"\x1f\x8b":
        raw = base64.b64decode(raw)
    payload = json.loads(gzip.decompress(raw).decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("helm release payload is not an object")
    return payload


def parse_helm_manifest(manifest_text: str) -> list[dict[str, Any]]:
    docs: list[dict[str, Any]] = []
    for doc in yaml.safe_load_all(manifest_text or ""):
        if isinstance(doc, dict) and doc.get("kind") and isinstance(doc.get("metadata"), dict):
            docs.append(doc)
    return docs


def _ref_from_obj(obj: dict[str, Any], *, default_namespace: str) -> Optional[ResourceRef]:
    meta = obj.get("metadata") or {}
    name = str(meta.get("name") or "").strip()
    kind = str(obj.get("kind") or "").strip()
    if not name or not kind:
        return None
    if kind in _CLUSTER_SCOPED:
        namespace = ""
    else:
        namespace = str(meta.get("namespace") or default_namespace or "").strip()
    return ResourceRef(kind=kind, name=name, namespace=namespace)


def _labels(obj: dict[str, Any]) -> dict[str, str]:
    meta = obj.get("metadata") or {}
    raw = meta.get("labels") or {}
    if not isinstance(raw, dict):
        return {}
    return {str(k): str(v) for k, v in raw.items()}


def _is_helm_storage_secret(ref: ResourceRef, release_name: str) -> bool:
    return ref.kind == "Secret" and ref.name.startswith(f"sh.helm.release.v1.{release_name}.")


def classify_release_inventory(
    *,
    release_name: str,
    namespace: str,
    lab_session_id: str,
    manifest_text: str,
    live_objects: Sequence[dict[str, Any]],
    chaos_crs: Sequence[dict[str, Any]],
    crds: Sequence[dict[str, Any]] = (),
    release_present: bool = True,
    controller_healthy: bool = False,
) -> dict[str, Any]:
    """Classify removal vs retain from the Helm release manifest.

    ``app.kubernetes.io/managed-by=Helm`` alone does not prove ownership.
    Membership in this release's manifest does. Missing AIO labels on a
    manifest object are recorded and do not mark the object foreign.
    Experiment CR ``chaosgen.io/run-id`` is not the lab session id, and this
    function never deletes those CRs.
    """
    manifest_docs = parse_helm_manifest(manifest_text)
    manifest_refs: dict[tuple[str, str, str], dict[str, Any]] = {}
    for doc in manifest_docs:
        ref = _ref_from_obj(doc, default_namespace=namespace)
        if ref is None:
            continue
        manifest_refs[ref.key()] = doc

    planned_removal: list[dict[str, Any]] = []
    release_owned_unlabeled: list[dict[str, Any]] = []
    foreign: list[dict[str, Any]] = []
    retained: list[dict[str, Any]] = []

    for (kind, obj_namespace, name), doc in manifest_refs.items():
        labels = _labels(doc)
        entry = {
            "kind": kind,
            "name": name,
            "namespace": obj_namespace,
            "in_release_manifest": True,
            "aio_labeled": labels.get("chaosgen.io/owned-by") == _OWNED_BY,
            "lab_session": labels.get("chaosgen.io/lab-session"),
        }
        if kind == "CustomResourceDefinition":
            entry["reason"] = "crd_not_removed"
            retained.append(entry)
            continue
        planned_removal.append(entry)
        if not entry["aio_labeled"]:
            release_owned_unlabeled.append(
                {"kind": kind, "name": name, "namespace": obj_namespace}
            )

    for obj in live_objects:
        ref = _ref_from_obj(obj, default_namespace=namespace)
        if ref is None or ref.kind not in _WORKLOAD_KINDS:
            continue
        if _is_helm_storage_secret(ref, release_name):
            planned_removal.append(
                {
                    "kind": ref.kind,
                    "name": ref.name,
                    "namespace": ref.namespace,
                    "in_release_manifest": False,
                    "aio_labeled": False,
                    "reason": "helm_release_secret",
                }
            )
            continue
        if ref.key() in manifest_refs:
            continue
        labels = _labels(obj)
        if (ref.kind, ref.name) in _NAMESPACE_DEFAULTS:
            retained.append(
                {
                    "kind": ref.kind,
                    "name": ref.name,
                    "namespace": ref.namespace,
                    "reason": "namespace_default_not_in_release",
                }
            )
            continue
        annotations = (obj.get("metadata") or {}).get("annotations") or {}
        leader = ""
        if isinstance(annotations, dict):
            leader = str(annotations.get("control-plane.alpha.kubernetes.io/leader") or "")
        if (
            ref.kind == "ConfigMap"
            and ref.name == release_name
            and "chaos-controller-manager" in leader
        ):
            retained.append(
                {
                    "kind": ref.kind,
                    "name": ref.name,
                    "namespace": ref.namespace,
                    "reason": "controller_leader_election_not_in_manifest",
                }
            )
            continue
        # Managed-by alone is not ownership. Outside the manifest, the object stays.
        foreign.append(
            {
                "kind": ref.kind,
                "name": ref.name,
                "namespace": ref.namespace,
                "managed_by": labels.get("app.kubernetes.io/managed-by"),
                "reason": "not_in_release_manifest",
            }
        )

    for crd in crds:
        ref = _ref_from_obj(crd, default_namespace="")
        if ref is None:
            continue
        retained.append(
            {
                "kind": "CustomResourceDefinition",
                "name": ref.name,
                "namespace": "",
                "reason": "crd_helm_retain",
            }
        )

    experiment_run_ids: list[str] = []
    aio_experiment = False
    foreign_crs = False
    cr_rows: list[dict[str, Any]] = []
    for cr in chaos_crs:
        meta = cr.get("metadata") or {}
        labels = _labels(cr)
        run_id = labels.get("chaosgen.io/run-id")
        if run_id:
            experiment_run_ids.append(run_id)
        owned = labels.get("chaosgen.io/owned-by") == _OWNED_BY
        if owned:
            aio_experiment = True
        else:
            foreign_crs = True
        cr_rows.append(
            {
                "kind": cr.get("kind"),
                "name": meta.get("name"),
                "namespace": meta.get("namespace"),
                "experiment_run_id": run_id,
                "lab_session_label": labels.get("chaosgen.io/lab-session"),
                "owned_by_aio": owned,
            }
        )

    return {
        "scan_complete": True,
        "unavailable": False,
        "release_present": release_present,
        "aio_owned": bool(release_present),
        "controller_healthy": controller_healthy,
        "foreign_crs": foreign_crs,
        "aio_experiment_crs": aio_experiment,
        "foreign_workloads": bool(foreign),
        "foreign_workload_refs": foreign,
        "release_owned_unlabeled": release_owned_unlabeled,
        "planned_removal": planned_removal,
        "retained": retained,
        "chaos_crs": cr_rows,
        "experiment_run_ids": experiment_run_ids,
        "lab_session_id": lab_session_id,
        "release_name": release_name,
        "namespace": namespace,
    }


def unresolved_orphan_rows(
    rows: Sequence[dict[str, Any]],
    chaos_crs: Sequence[dict[str, Any]],
    *,
    cluster_probe_ok: bool,
) -> list[dict[str, Any]]:
    """Historical orphan JSON is not an active run once the cluster CR is gone.

    If the cluster probe failed, every recorded row stays blocking (fail closed).
    A row that still matches a live CR stays blocking. Nothing here deletes a CR.
    """
    if not cluster_probe_ok:
        return [row for row in rows if isinstance(row, dict)]
    live: set[tuple[str, str, str]] = set()
    for cr in chaos_crs:
        meta = cr.get("metadata") or {}
        live.add(
            (
                str(cr.get("kind") or "").lower(),
                str(meta.get("namespace") or ""),
                str(meta.get("name") or ""),
            )
        )
    open_rows: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        key = (
            str(row.get("kind") or "").lower(),
            str(row.get("namespace") or ""),
            str(row.get("name") or ""),
        )
        if key in live:
            open_rows.append(row)
    return open_rows


def collect_active_run_evidence(
    *,
    orchestrator_state: Optional[str],
    memory_claim: bool,
    module_workers: Sequence[dict[str, Any]],
    orphan_rows: Sequence[dict[str, Any]],
    chaos_crs: Sequence[dict[str, Any]],
    cli_workers: Sequence[dict[str, Any]],
    probe_errors: Sequence[str] = (),
    lab_session_id: Optional[str] = None,
) -> dict[str, Any]:
    """Every supported path. A fresh process with no memory claim is not idle."""
    run_ids: list[str] = []
    for cr in chaos_crs:
        labels = _labels(cr)
        rid = labels.get("chaosgen.io/run-id")
        if rid:
            run_ids.append(rid)
    paths = [
        {
            "path": "orchestrator_fsm",
            "active": orchestrator_state in _ORCH_ACTIVE,
            "detail": orchestrator_state,
        },
        {
            "path": "mesh_memory_claim",
            "active": bool(memory_claim),
            "detail": "in-process only; false after API restart",
        },
        {
            "path": "module_workers",
            "active": any(bool(row.get("active")) for row in module_workers),
            "workers": list(module_workers),
        },
        {
            "path": "orphan_store",
            "active": len(list(orphan_rows)) > 0,
            "count": len(list(orphan_rows)),
        },
        {
            "path": "cluster_experiment_crs",
            "active": len(list(chaos_crs)) > 0,
            "experiment_run_ids": run_ids,
            "lab_session_id": lab_session_id,
            "note": "experiment run_id is not the lab session_id; CRs are not deleted here",
        },
        {
            "path": "lab_cli_workers",
            "active": len(list(cli_workers)) > 0,
            "workers": list(cli_workers),
        },
        {
            "path": "probe_errors",
            "active": len(list(probe_errors)) > 0,
            "errors": list(probe_errors),
        },
    ]
    return {
        "active": any(bool(p["active"]) for p in paths),
        "paths": paths,
        "memory_claim_is_sufficient": False,
    }


def module_worker_rows(orch: Any) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    modules = getattr(orch, "modules", None) or {}
    for name, mod in modules.items():
        fn = getattr(mod, "is_run_active", None)
        if not callable(fn):
            continue
        try:
            active = bool(fn())
        except Exception as exc:
            rows.append({"module": name, "active": True, "error": str(exc)})
            continue
        if active:
            rows.append({"module": name, "active": True})
    if getattr(orch, "_ctk_run_active", False):
        rows.append({"module": "orchestrator_ctk_flag", "active": True})
    return rows


def assess_connect_profile(
    *,
    profile_id: Optional[str],
    kubeconfig: Optional[str],
    context: Optional[str],
    helm: HelmResolution,
) -> BindingAssessment:
    reasons: list[str] = []
    kc = (kubeconfig or "").strip()
    ctx = (context or "").strip()
    if not profile_id and not kc:
        reasons.append("no active kubernetes connect profile")
    if not kc:
        reasons.append("connect profile kubeconfig is empty")
    elif not Path(kc).is_file():
        reasons.append(f"kubeconfig path is not a file: {kc}")
    if not ctx:
        reasons.append("connect profile context is empty")
    if helm.path is None:
        reasons.append(helm.reason or "helm executable not found")
    return BindingAssessment(
        available=not reasons,
        reasons=reasons,
        helm_path=helm.path,
        kubeconfig=kc or None,
        context=ctx or None,
        profile_id=profile_id,
    )


def active_kubernetes_profile(settings: Any) -> Any:
    connect = getattr(settings, "connect", None)
    if connect is None:
        return None
    from chaosgen.config.infra_id import _active_profile

    return _active_profile(connect, "kubernetes")


def kubernetes_profile_by_id(settings: Any, profile_id: str) -> Any:
    connect = getattr(settings, "connect", None)
    for p in getattr(connect, "kubernetes_profiles", None) or []:
        if getattr(p, "profile_id", None) == profile_id:
            return p
    return None


def cluster_ledger_path(fingerprint_key: str) -> Path:
    """Ledger of a chosen profile, one per cluster: profiles on the same cluster share one Chaos Mesh install.

    The cluster the default ledger already records (the Boutique lab) keeps that ledger, so it is never
    prepared twice under two session records.
    """
    from chaosgen.lab.mesh_session import MeshSessionStore, default_ledger_path

    base = default_ledger_path()
    held = MeshSessionStore(base).load()
    if held is not None and held.fingerprint_key == fingerprint_key:
        return base
    digest = hashlib.sha256(fingerprint_key.encode("utf-8")).hexdigest()[:16]
    return base.with_name(f"{base.stem}.{digest}{base.suffix}")


def tunnel_command_runner(inner: CommandRunner, profile: Any) -> CommandRunner:
    """Run kubectl/helm against the profile's tunnelled API server (127.0.0.1:<forward>).

    ``kubectl config`` calls are left alone so the fingerprint keeps the kubeconfig's own server name.
    The tunnel is leased per command, so it stays open for the whole of a long helm --wait.
    """
    from chaosgen.modules.profile_tunnel import TUNNELS, config_from_profile, kubeconfig_tls_name

    config = config_from_profile(profile.model_dump(mode="json"))
    if config is None:
        return inner
    tls_name = kubeconfig_tls_name(config.kubeconfig, config.context)

    def run(argv: Sequence[str], timeout: float) -> CommandResult:
        cmd = list(argv)
        tool = Path(cmd[0]).name.lower() if cmd else ""
        with TUNNELS.lease(config) as tunnel:
            port = tunnel.api_port
            if not port:
                return CommandResult(1, "", "the profile tunnel has no Kubernetes API forward")
            server = f"https://127.0.0.1:{port}"
            if tool.startswith("kubectl") and "config" not in cmd[1:]:
                cmd[1:1] = ["--server", server] + (["--tls-server-name", tls_name] if tls_name else [])
            elif tool.startswith("helm"):
                cmd += ["--kube-apiserver", server] + (["--kube-tls-server-name", tls_name] if tls_name else [])
            return inner(cmd, timeout)

    return run


def mesh_scope_install_args(scope: Any) -> list[str]:
    """Helm values that keep Chaos Mesh to the profile's namespaces and daemon nodes. Empty scope: none."""
    namespaces = list(getattr(scope, "namespaces", None) or [])
    nodes = list(getattr(scope, "daemon_nodes", None) or [])
    args: list[str] = []
    if namespaces:
        args += ["--set", "controllerManager.enableFilterNamespace=true"]
    if nodes:
        affinity = {"nodeAffinity": {"requiredDuringSchedulingIgnoredDuringExecution": {"nodeSelectorTerms": [
            {"matchExpressions": [{"key": "kubernetes.io/hostname", "operator": "In", "values": nodes}]}]}}}
        args += ["--set-json", "chaosDaemon.affinity=" + json.dumps(affinity, separators=(",", ":"))]
    return args


def annotate_mesh_namespaces(
    runner: CommandRunner, *, kubeconfig: str, context: str, namespaces: Sequence[str], enable: bool
) -> Optional[str]:
    """Mark (or unmark) the namespaces the filtered controller may act in. Returns an error, or None."""
    value = "chaos-mesh.org/inject=enabled" if enable else "chaos-mesh.org/inject-"
    for ns in namespaces:
        result = runner(["kubectl", "--kubeconfig", kubeconfig, "--context", context,
                         "annotate", "namespace", ns, value, "--overwrite"], 30)
        if result.returncode != 0:
            text = (result.stderr or result.stdout or f"exit {result.returncode}").strip()
            if enable or "not found" not in text:
                return f"namespace {ns}: {text}"
    return None


def probe_fingerprint(
    command_runner: CommandRunner,
    *,
    kubeconfig: str,
    context: str,
) -> ClusterFingerprint:
    base = ["kubectl", "--kubeconfig", kubeconfig, "--context", context]
    server = command_runner(
        [*base, "config", "view", "--minify", "-o", "jsonpath={.clusters[0].cluster.server}"],
        30,
    )
    uid = command_runner(
        [*base, "get", "ns", "kube-system", "-o", "jsonpath={.metadata.uid}"],
        30,
    )
    if server.returncode != 0 or uid.returncode != 0:
        raise RuntimeError(
            "fingerprint probe failed: "
            + (server.stderr or uid.stderr or "kubectl non-zero").strip()
        )
    fp = ClusterFingerprint(
        api_server=(server.stdout or "").strip(),
        kube_system_uid=(uid.stdout or "").strip(),
    )
    if not fp.verified():
        raise RuntimeError("fingerprint probe returned an empty server or kube-system uid")
    return fp


# --- START MODIFICATION ---
# Prepare must use the CRI of every node eligible for the daemon DaemonSet.
def probe_chaos_daemon_runtime(
    command_runner: CommandRunner, *, kubeconfig: str, context: str,
    only_nodes: Sequence[str] = (),
) -> tuple[str, str]:
    result = command_runner(
        ["kubectl", "--kubeconfig", kubeconfig, "--context", context,
         "get", "nodes", "-o", "json"],
        30,
    )
    if result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout or "node probe failed").strip())
    nodes = (json.loads(result.stdout or "{}").get("items") or [])
    if only_nodes:
        wanted = set(only_nodes)
        nodes = [n for n in nodes if ((n.get("metadata") or {}).get("labels") or {}).get("kubernetes.io/hostname") in wanted]
        if len(nodes) != len(wanted):
            raise RuntimeError("a daemon node of the profile's Mesh scope is not in the cluster")
    runtimes: set[tuple[str, str]] = set()
    for node in nodes:
        info = (node.get("status") or {}).get("nodeInfo") or {}
        runtime = str(info.get("containerRuntimeVersion") or "")
        kubelet = str(info.get("kubeletVersion") or "")
        if runtime.startswith("containerd://"):
            socket = (
                "/run/k3s/containerd/containerd.sock"
                if "+k3s" in kubelet
                else "/run/containerd/containerd.sock"
            )
            runtimes.add(("containerd", socket))
        elif runtime.startswith("docker://"):
            runtimes.add(("docker", "/var/run/docker.sock"))
        elif runtime.startswith("cri-o://"):
            runtimes.add(("crio", "/var/run/crio/crio.sock"))
        else:
            raise RuntimeError(f"unsupported or missing node runtime: {runtime!r}")
    if len(runtimes) != 1:
        raise RuntimeError("no nodes or mixed node runtimes; refusing Prepare")
    return next(iter(runtimes))


def probe_chaos_daemon_config(
    command_runner: CommandRunner, *, kubeconfig: str, context: str,
    namespace: str, expected: tuple[str, str]
) -> tuple[bool, str]:
    result = command_runner(
        ["kubectl", "--kubeconfig", kubeconfig, "--context", context,
         "get", "daemonset", "chaos-daemon", "--namespace", namespace,
         "-o", "json"],
        30,
    )
    if result.returncode != 0:
        return False, (result.stderr or "chaos-daemon DaemonSet probe failed").strip()
    ds = json.loads(result.stdout or "{}")
    template = ((ds.get("spec") or {}).get("template") or {}).get("spec") or {}
    containers = template.get("containers") or []
    daemon = next((c for c in containers if c.get("name") == "chaos-daemon"), None)
    if daemon is None:
        return False, "chaos-daemon container missing"
    cmd = daemon.get("command") or []
    runtime, socket = expected
    try:
        actual_runtime = cmd[cmd.index("--runtime") + 1]
        actual_socket = cmd[cmd.index("--runtime-socket-path") + 1]
    except (ValueError, IndexError):
        return False, "chaos-daemon runtime flags missing"
    mounts = {m.get("name"): m.get("mountPath") for m in daemon.get("volumeMounts") or []}
    volumes = {v.get("name"): (v.get("hostPath") or {}).get("path") for v in template.get("volumes") or []}
    expected_host_dir, socket_name = socket.rsplit("/", 1)
    if (
        actual_runtime != runtime
        or actual_socket != f"/host-run/{socket_name}"
        or mounts.get("socket-path") != "/host-run"
        or volumes.get("socket-path") != expected_host_dir
    ):
        return False, "chaos-daemon runtime or socket mount differs from node CRI"
    status = ds.get("status") or {}
    desired = int(status.get("desiredNumberScheduled") or 0)
    ready = int(status.get("numberReady") or 0)
    if desired < 1 or ready != desired:
        return False, f"chaos-daemon Ready {ready}/{desired}"
    return True, ""
# --- END MODIFICATION ---


def default_cli_worker_probe() -> list[dict[str, Any]]:
    """Read-only process names. Failure is reported by the caller as fail-closed."""
    if os.name == "nt":
        script = (
            "Get-CimInstance Win32_Process | "
            "Where-Object { $_.CommandLine } | "
            "Select-Object ProcessId, Name, CommandLine | ConvertTo-Json -Compress"
        )
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", script],
            capture_output=True,
            text=True,
            timeout=30,
            shell=False,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError((proc.stderr or "process probe failed").strip())
        text = (proc.stdout or "").strip()
        if not text:
            return []
        data = json.loads(text)
        rows = data if isinstance(data, list) else [data]
    else:
        proc = subprocess.run(
            ["ps", "-eo", "pid,args"],
            capture_output=True,
            text=True,
            timeout=30,
            shell=False,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError((proc.stderr or "ps failed").strip())
        rows = []
        for line in (proc.stdout or "").splitlines()[1:]:
            parts = line.strip().split(None, 1)
            if len(parts) == 2:
                rows.append({"ProcessId": parts[0], "CommandLine": parts[1]})
    matched: list[dict[str, Any]] = []
    for row in rows:
        cmd = str(row.get("CommandLine") or row.get("args") or "")
        if any(marker in cmd for marker in _CLI_MARKERS):
            matched.append(
                {
                    "pid": row.get("ProcessId") or row.get("pid"),
                    "marker": next(m for m in _CLI_MARKERS if m in cmd),
                }
            )
    return matched


def _unavailable_inventory(error: str) -> dict[str, Any]:
    return {
        "scan_complete": False,
        "unavailable": True,
        "error": error,
        "release_present": False,
        "aio_owned": False,
        "controller_healthy": False,
        "foreign_crs": False,
        "aio_experiment_crs": False,
        "foreign_workloads": False,
        "foreign_deleted": False,
    }


@dataclass
class BoundLab:
    session: Optional[MeshLabSession]
    assessment: BindingAssessment


def bind_from_orchestrator(
    orch: Any,
    *,
    command_runner: Optional[CommandRunner] = None,
    ledger_path: Optional[Path] = None,
    helm_resolution: Optional[HelmResolution] = None,
    cli_worker_probe: Optional[Callable[[], list[dict[str, Any]]]] = None,
    orphan_rows: Optional[Sequence[dict[str, Any]]] = None,
    list_chaos_crs: Optional[Callable[[], list[dict[str, Any]]]] = None,
    profile_id: Optional[str] = None,
) -> BoundLab:
    """Build a live session, or an unavailable assessment with no session.

    Defaults call kubectl/helm. Tests pass ``command_runner`` and never spawn
    the real binaries. This function does not uninstall.

    ``profile_id`` binds that Kubernetes profile with its own ledger; omitted, the active profile and the
    default ledger (the Boutique lab's path, unchanged).
    """
    from chaosgen.lab.mesh_session import MeshSessionStore, default_ledger_path
    from chaosgen.storage.orphan_store import read_orphans

    # During a run aimed at another profile _cg_settings is that run's view; the base keeps the operator's active one.
    settings = getattr(orch, "_cg_settings_base", None) or getattr(orch, "_cg_settings", None)
    if profile_id:
        profile = kubernetes_profile_by_id(settings, profile_id) if settings is not None else None
        if profile is None:
            return BoundLab(session=None, assessment=BindingAssessment(
                available=False, reasons=["no kubernetes connect profile with that id"], profile_id=profile_id))
    else:
        profile = active_kubernetes_profile(settings) if settings is not None else None
    profile_id = getattr(profile, "profile_id", None) if profile is not None else None
    kubeconfig = getattr(profile, "kubeconfig", None) if profile is not None else None
    context = getattr(profile, "context", None) if profile is not None else None
    helm = helm_resolution if helm_resolution is not None else resolve_helm_executable()
    assessment = assess_connect_profile(
        profile_id=profile_id,
        kubeconfig=kubeconfig,
        context=context,
        helm=helm,
    )
    if not assessment.available:
        return BoundLab(session=None, assessment=assessment)

    try:
        verified_chart = verify_prepare_chart()
    except ChartConfigError as exc:
        assessment.available = False
        assessment.reasons.append(str(exc))
        return BoundLab(session=None, assessment=assessment)

    runner = command_runner or subprocess_command
    if getattr(getattr(profile, "tunnel", None), "enabled", False) is True:
        try:
            runner = tunnel_command_runner(runner, profile)
        except Exception as exc:
            assessment.available = False
            assessment.reasons.append(f"profile tunnel: {exc}")
            return BoundLab(session=None, assessment=assessment)
    scope = getattr(profile, "mesh", None)
    scope_namespaces = list(getattr(scope, "namespaces", None) or [])
    scope_nodes = list(getattr(scope, "daemon_nodes", None) or [])
    try:
        fp = probe_fingerprint(
            runner,
            kubeconfig=str(assessment.kubeconfig),
            context=str(assessment.context),
        )
    except Exception as exc:
        assessment.available = False
        assessment.reasons.append(f"fingerprint unavailable: {exc}")
        return BoundLab(session=None, assessment=assessment)
    assessment.fingerprint_key = fp.key()

    path = ledger_path or (cluster_ledger_path(fp.key()) if profile_id else default_ledger_path())
    store = MeshSessionStore(path)
    record = store.load()

    pin = _pin_for_record(record, verified_chart)
    evidence_box: dict[str, Any] = {}
    session_holder: dict[str, MeshLabSession] = {}
    cli_cache: dict[str, Any] = {"at": 0.0, "rows": None, "error": None}

    def _resolve() -> ClusterFingerprint:
        return probe_fingerprint(
            runner,
            kubeconfig=str(assessment.kubeconfig),
            context=str(assessment.context),
        )

    def _helm_runner(argv: Sequence[str]) -> dict[str, Any]:
        cmd = [str(assessment.helm_path), *list(argv)[1:]]
        verb = cmd[1] if len(cmd) > 1 else ""
        if verb == "upgrade" and (scope_namespaces or scope_nodes):
            err = annotate_mesh_namespaces(runner, kubeconfig=str(assessment.kubeconfig),
                                           context=str(assessment.context), namespaces=scope_namespaces, enable=True)
            if err:
                return {"success": False, "error": f"Mesh scope: {err}", "argv": cmd, "crds_retained": True}
            cmd += mesh_scope_install_args(scope)
        result = runner(cmd, 600)
        if verb == "uninstall" and result.returncode == 0 and scope_namespaces:
            err = annotate_mesh_namespaces(runner, kubeconfig=str(assessment.kubeconfig),
                                           context=str(assessment.context), namespaces=scope_namespaces, enable=False)
            if err:
                logger.warning("Mesh scope annotation not removed: %s", err)
        return {
            "success": result.returncode == 0,
            "error": None
            if result.returncode == 0
            else (result.stderr or result.stdout or f"exit {result.returncode}"),
            "argv": cmd,
            "crds_retained": True,
        }

    def _inventory(rec: MeshSessionRecord) -> dict[str, Any]:
        inv = _scan_inventory(
            runner,
            rec,
            kubeconfig=str(assessment.kubeconfig),
            context=str(assessment.context),
            helm_path=str(assessment.helm_path),
        )
        # MODIFIED: Release ownership and controller health do not prove the
        # daemon can address the node's container runtime.
        if rec.state in ("preparing", "needs_recovery") and inv.get("scan_complete"):
            try:
                expected = probe_chaos_daemon_runtime(
                    runner,
                    kubeconfig=str(assessment.kubeconfig),
                    context=str(assessment.context),
                    only_nodes=scope_nodes,
                )
                compatible, reason = probe_chaos_daemon_config(
                    runner,
                    kubeconfig=str(assessment.kubeconfig),
                    context=str(assessment.context),
                    namespace=rec.namespace,
                    expected=expected,
                )
            except Exception as exc:
                compatible, reason = False, str(exc)
            inv["daemon_runtime_compatible"] = compatible
            if reason:
                inv["daemon_runtime_error"] = reason
        return inv

    def _cli_workers() -> list[dict[str, Any]]:
        if cli_worker_probe is not None:
            return list(cli_worker_probe())
        now = time.monotonic()
        if cli_cache["rows"] is not None and now - float(cli_cache["at"]) < 15:
            if cli_cache["error"]:
                raise RuntimeError(str(cli_cache["error"]))
            return list(cli_cache["rows"])
        try:
            rows = default_cli_worker_probe()
        except Exception as exc:
            cli_cache["at"] = now
            cli_cache["rows"] = []
            cli_cache["error"] = str(exc)
            raise
        cli_cache["at"] = now
        cli_cache["rows"] = rows
        cli_cache["error"] = None
        return list(rows)

    def _active() -> bool:
        errors: list[str] = []
        crs: list[dict[str, Any]] = []
        workers: list[dict[str, Any]] = []
        try:
            if list_chaos_crs is not None:
                crs = list(list_chaos_crs())
            else:
                crs = _kubectl_chaos_crs(
                    runner,
                    kubeconfig=str(assessment.kubeconfig),
                    context=str(assessment.context),
                )
        except Exception as exc:
            errors.append(f"chaos cr probe: {exc}")
        try:
            workers = _cli_workers()
        except Exception as exc:
            errors.append(f"cli worker probe: {exc}")
        raw_orphans = list(orphan_rows) if orphan_rows is not None else list(read_orphans())
        cluster_probe_ok = not any(err.startswith("chaos cr probe") for err in errors)
        orphans = unresolved_orphan_rows(
            raw_orphans,
            crs,
            cluster_probe_ok=cluster_probe_ok,
        )
        held = session_holder.get("session")
        evidence = collect_active_run_evidence(
            orchestrator_state=getattr(orch, "state", None),
            memory_claim=bool(getattr(held, "_run_claimed", False)),
            module_workers=module_worker_rows(orch),
            orphan_rows=orphans,
            chaos_crs=crs,
            cli_workers=workers,
            probe_errors=errors,
            lab_session_id=getattr(record, "session_id", None) if record else None,
        )
        evidence_box["last"] = evidence
        return bool(evidence["active"])

    cluster = HelmClusterBinding(
        kubeconfig=str(assessment.kubeconfig),
        context=str(assessment.context),
        fingerprint_key=(record.fingerprint_key if record and record.fingerprint_key else fp.key()),
    )
    session = build_mesh_lab_session(
        ledger_path=path,
        helm_runner=_helm_runner,
        resolve_fingerprint=_resolve,
        inventory_scan=_inventory,
        active_run_check=_active,
        pin=pin,
        cluster=cluster,
        require_cluster_binding=True,
        post_install_probe=_inventory,
        runtime_probe=lambda: probe_chaos_daemon_runtime(
            runner,
            kubeconfig=str(assessment.kubeconfig),
            context=str(assessment.context),
            only_nodes=scope_nodes,
        ),
        release_preflight=lambda: read_only_release_scan(
            runner,
            helm_path=str(assessment.helm_path),
            kubeconfig=str(assessment.kubeconfig),
            context=str(assessment.context),
            release_name=pin.release_name,
            namespace=pin.namespace,
        ),
    )
    session_holder["session"] = session
    session.last_active_run_evidence = evidence_box  # type: ignore[attr-defined]
    session.binding_assessment = assessment  # type: ignore[attr-defined]
    return BoundLab(session=session, assessment=assessment)


def profile_mesh_session(
    orch: Any, profile_id: str, *, bind: Optional[Callable[..., BoundLab]] = None
) -> tuple[Optional[MeshLabSession], BindingAssessment]:
    """The Lab Mesh session of a chosen Kubernetes profile, cached on the orchestrator.

    The Analyze panel and a run aimed at that profile share this one object, so a run's claim and Prepare/End
    lab see each other. A saved change to the profile (scope, tunnel, kubeconfig) binds afresh.
    """
    cache = getattr(orch, "_mesh_lab_sessions", None)
    if cache is None:
        cache = orch._mesh_lab_sessions = {}
    settings = getattr(orch, "_cg_settings_base", None) or getattr(orch, "_cg_settings", None)
    profile = kubernetes_profile_by_id(settings, profile_id) if settings is not None else None
    key = profile.model_dump_json() if profile is not None else ""
    held = cache.get(profile_id)
    if held is not None and held[0] == key:
        return held[1], held[1].binding_assessment
    bound = (bind or bind_from_orchestrator)(orch, profile_id=profile_id)
    if bound.session is not None:
        cache[profile_id] = (key, bound.session)
    else:
        cache.pop(profile_id, None)
    return bound.session, bound.assessment


def _pin_for_record(record: Optional[MeshSessionRecord], chart_path: Path) -> HelmPin:
    """Install pin always references the verified local chart, not a Helm repo name."""
    return HelmPin(
        chart=str(chart_path),
        chart_version=EXPECTED_CHART_VERSION,
        release_name=(record.release_name if record and record.release_name else "chaos-mesh"),
        namespace=(record.namespace if record and record.namespace else "chaos-mesh"),
    )


def read_only_release_scan(
    runner: CommandRunner,
    *,
    helm_path: str,
    kubeconfig: str,
    context: str,
    release_name: str,
    namespace: str,
) -> dict[str, Any]:
    """Helm status plus chart workloads. CRDs are not evidence of a release."""
    status = runner(
        [
            helm_path,
            "status",
            release_name,
            "--namespace",
            namespace,
            "--kubeconfig",
            kubeconfig,
            "--kube-context",
            context,
        ],
        60,
    )
    status_text = f"{status.stdout}\n{status.stderr}".strip()
    lowered = status_text.lower()
    if status.returncode != 0:
        if "not found" in lowered:
            release_present: Optional[bool] = False
        else:
            return {
                "release_present": None,
                "partial_workloads": None,
                "error": status_text[:500] or f"helm status exit {status.returncode}",
            }
    else:
        release_present = True

    listed = runner(
        [
            "kubectl",
            "--kubeconfig",
            kubeconfig,
            "--context",
            context,
            "get",
            "deployment,daemonset,statefulset,service",
            "--namespace",
            namespace,
            "-o",
            "name",
        ],
        60,
    )
    list_text = f"{listed.stdout}\n{listed.stderr}".strip()
    if listed.returncode != 0 and "not found" not in list_text.lower():
        return {
            "release_present": release_present,
            "partial_workloads": None,
            "error": list_text[:500] or "kubectl workload list failed",
        }
    workload_names = [
        line.strip()
        for line in listed.stdout.splitlines()
        if line.strip() and not line.lower().startswith("no resources")
    ]
    hooks = runner(
        [
            "kubectl",
            "--kubeconfig",
            kubeconfig,
            "--context",
            context,
            "get",
            "mutatingwebhookconfiguration,validatingwebhookconfiguration",
            "-o",
            "name",
        ],
        60,
    )
    hook_text = f"{hooks.stdout}\n{hooks.stderr}".strip()
    if hooks.returncode != 0 and "not found" not in hook_text.lower():
        return {
            "release_present": release_present,
            "partial_workloads": None,
            "error": hook_text[:500] or "kubectl webhook list failed",
        }
    hook_names = [
        line.strip()
        for line in hooks.stdout.splitlines()
        if line.strip() and "chaos-mesh" in line
    ]
    return {
        "release_present": release_present,
        "partial_workloads": bool(workload_names or hook_names),
        "error": None,
    }


def _scan_inventory(
    runner: CommandRunner,
    rec: MeshSessionRecord,
    *,
    kubeconfig: str,
    context: str,
    helm_path: str,
) -> dict[str, Any]:
    manifest = runner(
        [
            helm_path,
            "get",
            "manifest",
            rec.release_name,
            "--namespace",
            rec.namespace,
            "--kubeconfig",
            kubeconfig,
            "--kube-context",
            context,
        ],
        60,
    )
    if manifest.returncode != 0:
        return _unavailable_inventory(
            "helm get manifest failed: " + (manifest.stderr or manifest.stdout or "non-zero").strip()
        )
    try:
        live = _kubectl_release_objects(
            runner,
            kubeconfig=kubeconfig,
            context=context,
            namespace=rec.namespace,
            release_name=rec.release_name,
        )
        crs = _kubectl_chaos_crs(runner, kubeconfig=kubeconfig, context=context)
        crds = _kubectl_crds(runner, kubeconfig=kubeconfig, context=context)
    except Exception as exc:
        return _unavailable_inventory(f"inventory kubectl failed: {exc}")
    healthy = _controller_healthy(live)
    inventory = classify_release_inventory(
        release_name=rec.release_name,
        namespace=rec.namespace,
        lab_session_id=rec.session_id,
        manifest_text=manifest.stdout,
        live_objects=live,
        chaos_crs=crs,
        crds=crds,
        release_present=True,
        controller_healthy=healthy,
    )
    if rec.state == "needs_recovery":
        verified, reason = _verify_recovery_identity(
            runner,
            rec,
            manifest_text=manifest.stdout,
            live_objects=live,
            kubeconfig=kubeconfig,
            context=context,
            helm_path=helm_path,
        )
        inventory["recovery_identity_verified"] = verified
        if reason:
            inventory["recovery_identity_error"] = reason
    return inventory


def _verify_recovery_identity(
    runner: CommandRunner,
    rec: MeshSessionRecord,
    *,
    manifest_text: str,
    live_objects: Sequence[dict[str, Any]],
    kubeconfig: str,
    context: str,
    helm_path: str,
) -> tuple[bool, str]:
    """Prove an existing release belongs to this ledger before recovering it."""
    metadata = runner(
        [helm_path, "get", "metadata", rec.release_name, "--namespace", rec.namespace,
         "--kubeconfig", kubeconfig, "--kube-context", context, "-o", "json"],
        60,
    )
    if metadata.returncode != 0:
        return False, "Helm release metadata unavailable"
    try:
        release = json.loads(metadata.stdout)
    except (TypeError, ValueError):
        return False, "Helm release metadata invalid"
    expected = {
        "name": rec.release_name,
        "namespace": rec.namespace,
        "chart": "chaos-mesh",
        "version": rec.chart_version,
        "status": "deployed",
    }
    if any(release.get(key) != value for key, value in expected.items()):
        return False, "Helm release name, namespace, chart, version, or status mismatch"

    manifest = parse_helm_manifest(manifest_text)
    if not manifest:
        return False, "Helm release manifest empty"
    live_refs = {
        ref.key(): obj
        for obj in live_objects
        if (ref := _ref_from_obj(obj, default_namespace=rec.namespace)) is not None
    }
    for doc in manifest:
        ref = _ref_from_obj(doc, default_namespace=rec.namespace)
        if ref is None:
            return False, "Helm release manifest has an unidentifiable object"
        key = ref.key()
        live = live_refs.get(key)
        if live is None:
            return False, f"Helm release object missing: {ref.kind}/{ref.name}"
        if (
            ref.kind == "Service"
            and ref.name == "chaos-dashboard"
            and ref.namespace == rec.namespace
        ):
            continue
        for obj in (doc, live):
            labels = _labels(obj)
            if labels.get("chaosgen.io/lab-session") != rec.session_id:
                return False, f"lab session label mismatch: {ref.kind}/{ref.name}"
            if labels.get("chaosgen.io/owned-by") != _OWNED_BY:
                return False, f"AIO ownership label mismatch: {ref.kind}/{ref.name}"
    return True, ""


def _controller_healthy(objects: Sequence[dict[str, Any]]) -> bool:
    for obj in objects:
        if obj.get("kind") != "Deployment":
            continue
        name = str((obj.get("metadata") or {}).get("name") or "")
        if name != "chaos-controller-manager":
            continue
        status = obj.get("status") or {}
        desired = int(status.get("replicas") or 0)
        ready = int(status.get("readyReplicas") or 0)
        return desired > 0 and ready == desired
    return False


def _kubectl_base(kubeconfig: str, context: str) -> list[str]:
    return ["kubectl", "--kubeconfig", kubeconfig, "--context", context]


def _kubectl_json(runner: CommandRunner, argv: Sequence[str]) -> dict[str, Any]:
    result = runner(argv, 60)
    if result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout or "kubectl failed").strip())
    data = json.loads(result.stdout or "{}")
    if not isinstance(data, dict):
        raise RuntimeError("kubectl JSON was not an object")
    return data


def _kubectl_release_objects(
    runner: CommandRunner,
    *,
    kubeconfig: str,
    context: str,
    namespace: str,
    release_name: str,
) -> list[dict[str, Any]]:
    base = _kubectl_base(kubeconfig, context)
    namespaced = _kubectl_json(
        runner,
        [
            *base,
            "get",
            "deploy,ds,sts,svc,cm,secret,sa,role,rolebinding",
            "-n",
            namespace,
            "-o",
            "json",
        ],
    )
    cluster = _kubectl_json(
        runner,
        [
            *base,
            "get",
            "mutatingwebhookconfiguration,validatingwebhookconfiguration,clusterrole,clusterrolebinding",
            "-l",
            f"app.kubernetes.io/instance={release_name}",
            "-o",
            "json",
        ],
    )
    items = list(namespaced.get("items") or [])
    items.extend(cluster.get("items") or [])
    return [item for item in items if isinstance(item, dict)]


def _kubectl_chaos_crs(
    runner: CommandRunner,
    *,
    kubeconfig: str,
    context: str,
) -> list[dict[str, Any]]:
    base = _kubectl_base(kubeconfig, context)
    try:
        data = _kubectl_json(
            runner,
            [
                *base,
                "get",
                "stresschaos,networkchaos,podchaos,schedules.chaos-mesh.org,workflows.chaos-mesh.org",
                "-A",
                "-o",
                "json",
            ],
        )
    except RuntimeError as exc:
        # A cluster that never had Chaos Mesh has no chaos types, so no experiment can run there. Only when no
        # chaos-mesh.org CRD exists at all; a partial set still fails closed.
        if "doesn't have a resource type" not in str(exc):
            raise
        crds = runner([*base, "get", "crd", "-o", "name"], 60)
        if crds.returncode != 0 or "chaos-mesh.org" in (crds.stdout or ""):
            raise
        return []
    return [item for item in (data.get("items") or []) if isinstance(item, dict)]


def _kubectl_crds(
    runner: CommandRunner,
    *,
    kubeconfig: str,
    context: str,
) -> list[dict[str, Any]]:
    base = _kubectl_base(kubeconfig, context)
    data = _kubectl_json(
        runner,
        [*base, "get", "crd", "-o", "json"],
    )
    rows = []
    for item in data.get("items") or []:
        if not isinstance(item, dict):
            continue
        name = str((item.get("metadata") or {}).get("name") or "")
        if name.endswith(".chaos-mesh.org"):
            item = dict(item)
            item["kind"] = item.get("kind") or "CustomResourceDefinition"
            rows.append(item)
    return rows
