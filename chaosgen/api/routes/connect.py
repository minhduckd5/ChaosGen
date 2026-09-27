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

from chaosgen.api.deps import GatewaySecretDep, OperatorDep
from chaosgen.config.settings import ChaosGenSettings, load_settings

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
