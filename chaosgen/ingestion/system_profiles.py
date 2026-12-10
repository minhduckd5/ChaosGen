"""Evidence system profiles: per-system parameters for the Analyze evidence pipeline.

See docs/adr-evidence-system-profiles.md. Form-first: the operator fills the analysis setup of a Bare Metal or
Kubernetes profile in Settings > Connect, and this module turns it into a validated Profile. A profile declares
labels and limits only; queries are built in code from a closed strategy set, so form values never become
query text. The Prometheus password is never part of a profile: it stays in the secrets file.

Boutique (Kubernetes) keeps its own collector in live_evidence.py and has no profile here.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import re
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SCHEMA = "evidence-system-profile/1"
DRIVERS = ("host", "kubernetes")
_LABEL_VALUE = re.compile(r"^[A-Za-z0-9_.:/-]{1,128}$")
_LABEL_NAME = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,63}$")
_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
_SERVER_NAME = re.compile(r"^[A-Za-z0-9.-]{1,253}$")
_USERNAME = re.compile(r"^[A-Za-z0-9._@-]{1,64}$")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def _selector(value: dict) -> dict:
    if not 1 <= len(value) <= 4:
        raise ValueError("A selector needs one to four labels")
    for key, label in value.items():
        if not _LABEL_NAME.match(key) or not isinstance(label, str) or not _LABEL_VALUE.match(label):
            raise ValueError("Selector labels must be plain names and values")
    return value


class Source(_Strict):
    origin: str
    auth: Literal["none", "basic"] = "none"
    username: str | None = None
    ca_file: str | None = None
    # Name the server certificate carries (e.g. prometheus-query.lab-obs-monolith.svc) when the tunnel is 127.0.0.1.
    tls_server_name: str | None = None

    @field_validator("origin")
    @classmethod
    def loopback_only(cls, value: str) -> str:
        # AIO connects only to an operator-opened tunnel; it never reaches the lab network itself.
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or parts.path not in ("", "/") or parts.query or parts.username or not parts.port:
            raise ValueError("Origin must be http(s)://127.0.0.1:<port>")
        if parts.hostname != "localhost" and not ipaddress.ip_address(parts.hostname).is_loopback:
            raise ValueError("Origin must be a loopback tunnel")
        return value.rstrip("/")

    @model_validator(mode="after")
    def consistent(self) -> Source:
        https = self.origin.startswith("https://")
        if self.auth == "basic" and not (self.username and _USERNAME.match(self.username)):
            raise ValueError("Basic auth needs a plain username")
        if self.auth == "basic" and not https:
            raise ValueError("Basic auth is only sent over https")
        if (self.ca_file or self.tls_server_name) and not https:
            raise ValueError("CA file and TLS server name apply to https only")
        if self.tls_server_name and not _SERVER_NAME.match(self.tls_server_name):
            raise ValueError("TLS server name must be a plain DNS name")
        return self


class Unit(_Strict):
    name: str
    # container: cAdvisor metrics of a Kubernetes workload's containers, whatever runs inside (JVM, Go, Node, ...).
    resources: Literal["node_exporter", "jvm_actuator", "container"]
    selector: dict[str, str]
    # container units only: the Deployment or StatefulSet name its pods are named after.
    workload: str | None = None

    _check = field_validator("selector")(classmethod(lambda cls, v: _selector(v)))

    @model_validator(mode="after")
    def workload_for_containers(self) -> Unit:
        if self.resources == "container" and not (self.workload and _NAME.match(self.workload)):
            raise ValueError("A container unit needs its workload: the Deployment or StatefulSet name")
        if self.resources != "container" and self.workload is not None:
            raise ValueError("Only container units name a workload")
        return self

    @field_validator("name")
    @classmethod
    def plain_name(cls, value: str) -> str:
        if not _NAME.match(value):
            raise ValueError("Unit names are lowercase words joined by hyphens")
        return value


class EntryPoint(_Strict):
    name: str
    kind: Literal["micrometer_http", "nginx_alloy"]
    selector: dict[str, str]
    exclude_uri: str | None = None
    # The entry point this one forwards to (nginx -> backend-api): the pair splits latency onto the path between.
    upstream: str | None = None

    _check = field_validator("selector")(classmethod(lambda cls, v: _selector(v)))

    @field_validator("exclude_uri")
    @classmethod
    def plain_pattern(cls, value: str | None) -> str | None:
        if value is not None and not re.fullmatch(r"[A-Za-z0-9_/.*-]{1,64}", value):
            raise ValueError("exclude_uri allows a simple path pattern only")
        return value

    @model_validator(mode="after")
    def uri_filter_fits_kind(self) -> EntryPoint:
        if self.kind == "nginx_alloy" and self.exclude_uri:
            raise ValueError("An nginx access-log entry point has no URI label to exclude")
        return self


class AccessLog(_Strict):
    """A gateway or web server access log in Loki. Only line counts by HTTP status class are read (per minute, and
    per second around a host fault's recovery)."""

    name: str
    selector: dict[str, str]
    status_field: str = "status"
    entry_point: str | None = None

    _check = field_validator("selector")(classmethod(lambda cls, v: _selector(v)))

    @field_validator("name")
    @classmethod
    def plain_name(cls, value: str) -> str:
        if not _NAME.match(value):
            raise ValueError("Access log names are lowercase words joined by hyphens")
        return value

    @field_validator("status_field")
    @classmethod
    def plain_field(cls, value: str) -> str:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", value):
            raise ValueError("Status field is a plain JSON key, e.g. status")
        return value


class Impact(_Strict):
    error_floor_per_second: float = Field(gt=0, le=10)
    # Fixed SLO limits (seconds, errors/second); absent when the operator set none, so older digests are unchanged.
    slo_latency_p95_seconds: float | None = Field(default=None, gt=0, le=60)
    slo_error_rate_per_second: float | None = Field(default=None, gt=0, le=100)

    def slo(self) -> dict[str, float]:
        """{impact signal: fixed limit} for http_evidence.evaluate."""
        return {signal: value for signal, value in (("latency_p95", self.slo_latency_p95_seconds),
                                                    ("error_rate", self.slo_error_rate_per_second)) if value}


class Profile(_Strict):
    schema_: Literal["evidence-system-profile/1"] = Field(alias="schema")
    id: str
    name: str = Field(min_length=1, max_length=64)
    architecture: str = Field(min_length=1, max_length=32)
    site: str
    source_provenance: str = Field(min_length=1, max_length=128)
    source: Source
    scrape_interval_seconds: int = Field(ge=5, le=60)
    rate_window: Literal["1m", "2m", "5m"]
    retention_seconds: int = Field(ge=86400, le=31 * 86400)
    baseline_hours: int = Field(ge=1, le=24)
    calibration: Literal["provisional", "calibrated"]
    # host: a unit is one machine or process, found by its instance label.
    # kubernetes_pod: a unit is an app in a namespace; its pod_uid label says which pod served each minute.
    identity: Literal["host", "kubernetes_pod"]
    units: tuple[Unit, ...] = Field(min_length=1, max_length=16)
    entry_points: tuple[EntryPoint, ...] = Field(max_length=4)
    # Loki behind the same kind of loopback tunnel; read only for access-log counts.
    log_source: Source | None = None
    access_logs: tuple[AccessLog, ...] = Field(default=(), max_length=4)
    impact: Impact
    # Known gaps shown in every report, so a quiet result is never read as proof of health.
    blind_spots: tuple[str, ...] = Field(default=(), max_length=8)

    @field_validator("blind_spots")
    @classmethod
    def short_lines(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if any(not 1 <= len(line) <= 160 for line in value):
            raise ValueError("Each blind spot is one line of at most 160 characters")
        return value

    @model_validator(mode="after")
    def consistent(self) -> Profile:
        if not _NAME.match(self.id):
            raise ValueError("Profile id must be a plain name")
        names = [u.name for u in self.units] + [e.name for e in self.entry_points] + [a.name for a in self.access_logs]
        if len(set(names)) != len(names):
            raise ValueError("Unit, entry-point and access-log names must be unique")
        if self.access_logs and self.log_source is None:
            raise ValueError("Access logs need the profile's Loki URL")
        entries = {e.name for e in self.entry_points}
        if any(a.entry_point and a.entry_point not in entries for a in self.access_logs):
            raise ValueError("An access log's entry point must name one of the profile's entry points")
        if any(e.upstream and (e.upstream == e.name or e.upstream not in entries) for e in self.entry_points):
            raise ValueError("An entry point's upstream must name another of the profile's entry points")
        seconds = int(self.rate_window[:-1]) * 60
        if seconds < 4 * self.scrape_interval_seconds:
            raise ValueError("rate_window must hold at least four scrapes")
        if self.baseline_hours * 3600 >= self.retention_seconds:
            raise ValueError("Baseline must fit inside retention")
        if self.identity == "host" and any(u.resources == "container" for u in self.units):
            raise ValueError("Container units read cAdvisor in a Kubernetes cluster; use a Kubernetes profile")
        required = "instance" if self.identity == "host" else "namespace"
        if any(required not in u.selector for u in self.units):
            raise ValueError(f"Every unit needs its {required} label for this kind of system")
        if self.identity == "kubernetes_pod" and any(u.resources == "node_exporter" for u in self.units):
            raise ValueError("Kubernetes units read the app's JVM metrics or its containers (cAdvisor); host metrics are not scraped there")
        return self


def _selector_of(row: dict[str, Any], *keys: str) -> dict[str, str]:
    return {key: row.get(key) for key in keys if row.get(key)} | {"job": row.get("job")}


def _unit(row: dict[str, Any], host: bool) -> dict[str, Any]:
    if row.get("resources") == "container":
        # cAdvisor series carry one job per node scraper, so a container unit is found by namespace and workload only.
        return {"name": row.get("name"), "resources": "container", "workload": row.get("workload") or None,
                "selector": {"namespace": row.get("namespace")} if row.get("namespace") else {}}
    return {"name": row.get("name"), "resources": row.get("resources"),
            "selector": _selector_of(row, "instance") if host else _selector_of(row, "namespace", "instance")}


def _entry_point(row: dict[str, Any]) -> dict[str, Any]:
    kind = row.get("kind") or "micrometer_http"
    # The form keeps its /actuator.* default when the kind is switched; it means nothing for nginx.
    entry = {"name": row.get("name"), "kind": kind, "selector": _selector_of(row, "namespace", "instance"),
             "exclude_uri": (row.get("exclude_uri") or None) if kind == "micrometer_http" else None}
    # Added only when set, so entry points without one keep the profile digest and earlier captures.
    return entry | ({"upstream": row["upstream"]} if row.get("upstream") else {})


def from_connect_profile(driver: str, profile: dict[str, Any]) -> tuple[Profile, str]:
    """Build the Profile for a saved Connect profile; raise ValueError when its analysis setup is incomplete.

    The digest covers every field, so a capture taken before an edit is refused against the edited profile.
    """
    if driver not in DRIVERS:
        raise ValueError("Only Bare Metal and Kubernetes profiles can be analysed")
    telemetry = profile.get("telemetry") or {}
    if not telemetry.get("enabled"):
        raise ValueError("Telemetry is not enabled on this profile")
    floor = telemetry.get("error_floor_per_minute")
    host = driver == "host"
    username = (profile.get("prometheus_username") or "").strip()
    data = {
        "schema": SCHEMA, "id": profile.get("profile_id"), "name": profile.get("name") or driver,
        "architecture": profile.get("architecture") or ("client_server" if host else "monolith"),
        "site": (profile.get("environment") or "bare_metal") if host else "kubernetes",
        "source_provenance": f"{driver}-profile-{profile.get('profile_id')}",
        "source": {"origin": profile.get("prometheus_url") or "",
                   "auth": "basic" if username else "none", "username": username or None,
                   "ca_file": (profile.get("prometheus_ca_file") or "").strip() or None,
                   "tls_server_name": (profile.get("prometheus_tls_server_name") or "").strip() or None},
        "scrape_interval_seconds": telemetry.get("scrape_interval_seconds"),
        "rate_window": telemetry.get("rate_window"),
        "retention_seconds": int(telemetry.get("retention_days") or 0) * 86400,
        "baseline_hours": telemetry.get("baseline_hours"),
        "calibration": "provisional", "identity": "host" if host else "kubernetes_pod",
        "units": [_unit(u, host) for u in telemetry.get("units") or []],
        "entry_points": [_entry_point(e) for e in telemetry.get("entry_points") or []],
        "impact": {"error_floor_per_second": floor / 60 if isinstance(floor, (int, float)) else None,
                   **_slo(telemetry)},
        "blind_spots": [line for line in telemetry.get("blind_spots") or [] if line.strip()],
    }
    access = [{"name": a.get("name"), "status_field": a.get("status_field") or "status",
               "selector": {k: a.get(k) for k in ("namespace", "container", "host", "service") if a.get(k)},
               "entry_point": a.get("entry_point") or None}
              for a in telemetry.get("access_logs") or []]
    if access and not (profile.get("loki_url") or "").strip():
        raise ValueError("Access logs need the profile's Loki URL (a local tunnel, e.g. https://127.0.0.1:19290)")
    if access:
        # Added only when present, so profiles without access logs keep their digest and earlier captures.
        # Same gateway login and CA as Prometheus; only the certificate name differs.
        data["access_logs"] = access
        data["log_source"] = {**data["source"], "origin": profile.get("loki_url") or "",
                              "tls_server_name": (profile.get("loki_tls_server_name") or "").strip() or None}
    built = Profile.model_validate(data)
    return built, hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def _slo(telemetry: dict[str, Any]) -> dict[str, float]:
    """Only the SLO limits the operator set, converted to the units the analysis uses."""
    latency, errors = telemetry.get("slo_latency_p95_ms"), telemetry.get("slo_errors_per_minute")
    out = {}
    if isinstance(latency, (int, float)) and not isinstance(latency, bool):
        out["slo_latency_p95_seconds"] = latency / 1000
    if isinstance(errors, (int, float)) and not isinstance(errors, bool):
        out["slo_error_rate_per_second"] = errors / 60
    return out


def from_host_profile(host: dict[str, Any]) -> tuple[Profile, str]:
    return from_connect_profile("host", host)


def problem(exc: Exception) -> str:
    """One readable line for the Settings form, without echoing the submitted values."""
    errors = getattr(exc, "errors", None)
    if callable(errors):
        first = errors()[0]
        where = ".".join(str(part) for part in first.get("loc", ()))
        return (where + ": " if where else "") + str(first.get("msg", "invalid"))
    return str(exc)
