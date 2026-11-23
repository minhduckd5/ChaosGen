"""Saved-config connect probes. No persistence. No caller-supplied endpoints."""

from __future__ import annotations

import json
import socket
import threading
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlparse

import yaml
from fastapi import APIRouter, HTTPException, Request

from chaosgen.advisor.chaos_eligibility import is_non_injectable_service, target_role
from chaosgen.api.deps import GatewaySecretDep, OperatorDep, OrchestratorDep
from chaosgen.config.infra_id import profile_infra_id, resolve_infra_id_from_settings
from chaosgen.config.settings import ChaosGenSettings, load_settings
from chaosgen.evaluation.target_contract import has_target_verification

router = APIRouter(prefix="/v1/connect", tags=["connect"])

PROBE_TIMEOUT_SECONDS = 5.0
_FORBIDDEN_KEYS = frozenset(
    {
        "host",
        "url",
        "compose_file",
        "kubeconfig",
        "server",
        "bootstrap",
        "admin_api_url",
        "api_url",
        "path",
    }
)


def dial_saved_endpoint(target: str, timeout: float) -> bool:
    """Open the already-saved endpoint. Tests replace this. Never used with caller URLs."""
    raw = (target or "").strip()
    if raw.startswith("unix://"):
        path = raw[len("unix://") :]
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.settimeout(timeout)
            sock.connect(path)
            return True
        finally:
            sock.close()
    parsed = urlparse(raw if "://" in raw else f"tcp://{raw}")
    host = parsed.hostname
    if not host:
        return False
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    with socket.create_connection((host, port), timeout=timeout):
        return True


def stat_saved_path(path: str) -> bool:
    return Path(path).expanduser().is_file()


def _reject_overrides(body: Optional[dict[str, Any]], *, allowed: frozenset[str]) -> dict[str, Any]:
    payload = body or {}
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="arbitrary_endpoint_rejected")
    if _FORBIDDEN_KEYS.intersection(payload):
        raise HTTPException(status_code=422, detail="arbitrary_endpoint_rejected")
    extra = set(payload) - allowed
    if extra:
        raise HTTPException(status_code=422, detail="arbitrary_endpoint_rejected")
    return payload


def _bounded(fn: Callable[[], tuple[bool, str]]) -> tuple[bool, str]:
    box: dict[str, Any] = {}

    def runner() -> None:
        try:
            box["result"] = fn()
        except Exception:
            box["result"] = (False, "unreachable")

    worker = threading.Thread(target=runner, daemon=True)
    worker.start()
    worker.join(PROBE_TIMEOUT_SECONDS)
    if worker.is_alive():
        return False, "timeout"
    ok, message = box.get("result", (False, "unreachable"))
    return bool(ok), str(message)


def _result(ok: bool, target: str, message: str) -> dict[str, Any]:
    return {"ok": ok, "target": target, "message": message}


def _saved() -> ChaosGenSettings:
    return load_settings()


async def _json_body(request: Request) -> Optional[dict[str, Any]]:
    raw = await request.body()
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=422, detail="arbitrary_endpoint_rejected") from exc
    if data is None:
        return None
    if not isinstance(data, dict):
        raise HTTPException(status_code=422, detail="arbitrary_endpoint_rejected")
    return data


def _cluster_server(path: Path, context_name: str) -> str:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    contexts = {
        str(item.get("name")): item.get("context") or {}
        for item in (data.get("contexts") or [])
        if isinstance(item, dict) and item.get("name")
    }
    selected = context_name or str(data.get("current-context") or "")
    context = contexts.get(selected) or {}
    cluster_name = str(context.get("cluster") or "")
    clusters = {
        str(item.get("name")): (item.get("cluster") or {})
        for item in (data.get("clusters") or [])
        if isinstance(item, dict) and item.get("name")
    }
    server = str((clusters.get(cluster_name) or {}).get("server") or "").strip()
    return server


def _kube_context_names(path: Path) -> set[str]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    names = {
        str(item.get("name"))
        for item in (data.get("contexts") or [])
        if isinstance(item, dict) and item.get("name")
    }
    current = data.get("current-context")
    if current:
        names.add(str(current))
    return names


@router.post("/kubernetes/test")
async def test_kubernetes(
    request: Request,
    operator: OperatorDep = None,
    _: GatewaySecretDep = None,
) -> dict[str, Any]:
    payload = _reject_overrides(await _json_body(request), allowed=frozenset({"context"}))
    settings = _saved()
    kube = (settings.connect.kubernetes.kubeconfig or settings.inject.kubeconfig or "").strip()
    if not kube:
        raise HTTPException(status_code=422, detail="saved kubernetes kubeconfig is missing")
    path = Path(kube).expanduser()
    label = path.name
    if not path.is_file():
        return _result(False, label, "unreachable")
    try:
        known = _kube_context_names(path)
    except Exception:
        return _result(False, label, "unreachable")
    requested = str(payload.get("context") or "").strip()
    if requested and requested not in known:
        raise HTTPException(status_code=422, detail="context is not in the saved kubeconfig")
    selected = requested or (settings.connect.kubernetes.context or "")
    if selected:
        label = selected
    try:
        server = _cluster_server(path, selected)
    except Exception:
        return _result(False, label, "unreachable")
    if not server:
        return _result(False, label, "unreachable")

    def run() -> tuple[bool, str]:
        ok = dial_saved_endpoint(server, PROBE_TIMEOUT_SECONDS)
        return ok, "connected" if ok else "unreachable"

    ok, message = _bounded(run)
    return _result(ok, label, message)


@router.post("/docker/test")
async def test_docker(
    request: Request,
    operator: OperatorDep = None,
    _: GatewaySecretDep = None,
) -> dict[str, Any]:
    _reject_overrides(await _json_body(request), allowed=frozenset())
    settings = _saved()
    host = (settings.connect.docker.host or "").strip()
    if not host:
        raise HTTPException(status_code=422, detail="saved docker host is missing")

    def run() -> tuple[bool, str]:
        ok = dial_saved_endpoint(host, PROBE_TIMEOUT_SECONDS)
        return ok, "connected" if ok else "unreachable"

    ok, message = _bounded(run)
    compose = (settings.connect.docker.compose_file or "").strip()
    if message != "timeout" and compose:
        exists = stat_saved_path(compose)
        message = f"{message}; compose_file={'exists' if exists else 'missing'}"
    return _result(ok, "saved-docker-host", message)


@router.post("/broker/test")
async def test_broker(
    request: Request,
    operator: OperatorDep = None,
    _: GatewaySecretDep = None,
) -> dict[str, Any]:
    payload = _reject_overrides(await _json_body(request), allowed=frozenset({"use"}))
    which = str(payload.get("use") or "bootstrap").strip()
    if which not in ("bootstrap", "admin"):
        raise HTTPException(status_code=422, detail="use must be bootstrap or admin")
    settings = _saved()
    saved = (
        settings.connect.broker.bootstrap
        if which == "bootstrap"
        else settings.connect.broker.admin_api_url
    )
    target = (saved or "").strip()
    if not target:
        raise HTTPException(status_code=422, detail=f"saved broker {which} is missing")
    label = str(settings.connect.broker.type or "saved-broker")

    def run() -> tuple[bool, str]:
        ok = dial_saved_endpoint(target, PROBE_TIMEOUT_SECONDS)
        return ok, "connected" if ok else "unreachable"

    ok, message = _bounded(run)
    return _result(ok, label, message)


@router.post("/toxiproxy/test")
async def test_toxiproxy(
    request: Request,
    operator: OperatorDep = None,
    _: GatewaySecretDep = None,
) -> dict[str, Any]:
    """Probe the saved Toxiproxy API endpoint without accepting caller URLs."""
    # MODIFIED: Toxiproxy follows the same saved-config-only probe contract as
    # the other connect profiles; arbitrary endpoint overrides are rejected.
    payload = _reject_overrides(await _json_body(request), allowed=frozenset())
    del payload
    settings = _saved()
    target = (settings.connect.toxiproxy.api_url or "").strip()
    if not target:
        raise HTTPException(status_code=422, detail="saved toxiproxy api_url is missing")

    def run() -> tuple[bool, str]:
        ok = dial_saved_endpoint(target, PROBE_TIMEOUT_SECONDS)
        return ok, "connected" if ok else "unreachable"

    ok, message = _bounded(run)
    return _result(ok, "saved toxiproxy", message)


@router.post("/host/test")
async def test_host(
    request: Request,
    operator: OperatorDep = None,
    _: GatewaySecretDep = None,
) -> dict[str, Any]:
    """TCP reachability of saved host hostname:port (SSH transport)."""
    payload = _reject_overrides(await _json_body(request), allowed=frozenset({"profile_id"}))
    settings = _saved()
    profile_id = str(payload.get("profile_id") or "").strip()
    hostname = ""
    port = 22
    label = "saved-host"
    if profile_id:
        for p in settings.connect.host_profiles or []:
            if p.profile_id == profile_id:
                hostname = (p.hostname or "").strip()
                port = int(p.port or 22)
                label = p.name or profile_id
                break
        if not hostname:
            raise HTTPException(status_code=422, detail="host profile_id not found or hostname missing")
    else:
        hostname = (settings.connect.host.hostname or "").strip()
        port = int(settings.connect.host.port or 22)
        if not hostname:
            raise HTTPException(status_code=422, detail="saved host hostname is missing")

    target = f"{hostname}:{port}"

    def run() -> tuple[bool, str]:
        ok = dial_saved_endpoint(target, PROBE_TIMEOUT_SECONDS)
        return ok, "connected" if ok else "unreachable"

    ok, message = _bounded(run)
    return _result(ok, label, message)


def _container_names(item: Any) -> tuple[str, ...]:
    spec = getattr(getattr(getattr(item, "spec", None), "template", None), "spec", None)
    return tuple(sorted(c.name for c in (getattr(spec, "containers", None) or []) if getattr(c, "name", None)))


def list_profile_workloads(profile: Any) -> tuple[list[tuple[str, str, tuple[str, ...]]], str]:
    """Read-only (namespace, name, container names) of Deployments and StatefulSets. Tests replace this."""
    from kubernetes import client, config
    from kubernetes.client.rest import ApiException

    # A private client: load_kube_config would replace the process-wide cluster used for injection.
    configuration = client.Configuration()
    configuration.retries = 0  # must be set before the connection pool is built
    api = config.new_client_from_config(
        config_file=str(Path(profile.kubeconfig).expanduser()), context=profile.context or None,
        client_configuration=configuration,
    )
    apps = client.AppsV1Api(api)
    options = {"_request_timeout": PROBE_TIMEOUT_SECONDS / 2}
    try:
        items = (apps.list_deployment_for_all_namespaces(**options).items
                 + apps.list_stateful_set_for_all_namespaces(**options).items)
        scope = "cluster"
    except ApiException as exc:
        if exc.status != 403:
            raise
        namespace = profile.default_namespace or "default"
        items = (apps.list_namespaced_deployment(namespace, **options).items
                 + apps.list_namespaced_stateful_set(namespace, **options).items)
        scope = "namespace"
    return [(item.metadata.namespace, item.metadata.name, _container_names(item)) for item in items], scope


def active_profile_containers(settings: Any) -> Callable[[str, str], Optional[list[str]]]:
    """Container names per workload on the active profile, read once on first use (read-only, bounded)."""
    cache: dict[str, Any] = {}

    def lookup(namespace: str, name: str) -> Optional[list[str]]:
        if "rows" not in cache:
            infra_id = resolve_infra_id_from_settings(settings)
            profile = next((p for p in settings.connect.kubernetes_profiles
                            if profile_infra_id("kubernetes", p.profile_id) == infra_id), None)
            cache["rows"] = None
            if profile is not None and profile.kubeconfig:
                def run() -> tuple[bool, str]:
                    cache["rows"] = list_profile_workloads(profile)[0]
                    return True, "connected"
                if not _bounded(run)[0]:
                    cache["rows"] = None
        for row in cache["rows"] or []:
            if (row[0], row[1]) == (namespace, name) and len(row) > 2:
                return list(row[2])
        return None
    return lookup


@router.post("/kubernetes/inventory", summary="List namespaces and workloads of a saved profile (read-only)")
def kubernetes_inventory(
    orch: OrchestratorDep,
    body: Optional[dict[str, Any]] = None,
    operator: OperatorDep = None,
    _: GatewaySecretDep = None,
) -> dict[str, Any]:
    payload = _reject_overrides(body, allowed=frozenset({"profile"}))
    settings = orch._cg_settings
    profiles = {profile_infra_id("kubernetes", p.profile_id): p for p in settings.connect.kubernetes_profiles}
    infra_id = str(payload.get("profile") or resolve_infra_id_from_settings(settings) or "")
    profile = profiles.get(infra_id)
    if profile is None:
        raise HTTPException(status_code=422, detail="profile is not a saved Kubernetes profile")
    if not profile.kubeconfig:
        raise HTTPException(status_code=422, detail="saved kubernetes kubeconfig is missing")

    found: dict[str, Any] = {}

    def run() -> tuple[bool, str]:
        found["rows"], found["scope"] = list_profile_workloads(profile)
        return True, "connected"

    ok, message = _bounded(run)
    if not ok:
        raise HTTPException(status_code=502, detail=f"Cluster inventory {message}. Check the profile in Settings.")

    namespaces: dict[str, list[dict[str, Any]]] = {}
    for namespace, name, *rest in sorted(set(found["rows"])):
        if namespace in settings.safety.blocked_namespaces:
            continue
        role = target_role(name, namespace, settings.safety.target_roles, infra_id)
        blocked = (
            name in settings.safety.blocked_services
            or is_non_injectable_service(name)
            or role not in (None, "application", "experiment_subject")
        )
        criteria = settings.evaluation.criteria_for(namespace=namespace, name=name)
        namespaces.setdefault(namespace, []).append(
            {"name": name, "role": role, "blocked": blocked, "has_check": has_target_verification(criteria, name),
             "containers": list(rest[0]) if rest else [],
             "has_abort": bool((criteria or {}).get("abort_if"))}
        )
    return {
        "profile": infra_id,
        "default_namespace": profile.default_namespace or "default",
        "scope": found["scope"],
        "namespaces": namespaces,
    }
