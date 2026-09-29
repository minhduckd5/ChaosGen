"""Emit a sanitized, read-only observability boundary snapshot on registry-vm."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path

import yaml


# --- START MODIFICATION ---
# Probe only installed configuration and effective listener/firewall state.
ROOT = Path("/opt/observability")
CONFIGS = {
    "compose": ROOT / "docker-compose.yml",
    "collector": ROOT / "config/otel/collector.yaml",
    "prometheus": ROOT / "config/prometheus/prometheus.yml",
    "recording_rules": ROOT / "config/prometheus/recording_rules.yaml",
    "loki": ROOT / "config/loki/loki.yaml",
    "promtail": ROOT / "config/promtail/promtail.yaml",
    "tempo": ROOT / "config/tempo/tempo.yaml",
}
CONTAINERS = {
    "obs-prometheus": "9090/tcp",
    "obs-loki": "3100/tcp",
    "obs-otel-collector": ("4317/tcp", "4318/tcp"),
    "obs-tempo": "4317/tcp",
}


def _run(*args: str) -> str:
    return subprocess.run(
        args, check=True, capture_output=True, text=True, timeout=12,
    ).stdout.strip()


def _hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _bindings(name: str, container_ports: str | tuple[str, ...]) -> dict[str, list[str]]:
    info = json.loads(_run("docker", "inspect", name))[0]["NetworkSettings"]["Ports"]
    ports = (container_ports,) if isinstance(container_ports, str) else container_ports
    return {
        port: sorted(
            f"{row['HostIp']}:{row['HostPort']}"
            for row in (info.get(port) or [])
        )
        for port in ports
    }


def probe() -> dict:
    loaded = {
        name: yaml.safe_load(path.read_text(encoding="utf-8"))
        for name, path in CONFIGS.items()
    }
    prometheus = loaded["prometheus"]
    collector = loaded["collector"]
    promtail = loaded["promtail"]
    tempo = loaded["tempo"]
    cluster_actions = [
        str(item.get("action"))
        for item in collector.get("processors", {}).get("resource", {}).get("attributes", [])
        if item.get("key") == "cluster"
    ]
    scrape_targets = sorted({
        str(target)
        for job in prometheus.get("scrape_configs", [])
        for config in job.get("static_configs", [])
        for target in config.get("targets", [])
    })
    vm_log_labels = {
        str(label)
        for job in promtail.get("scrape_configs", [])
        for config in job.get("static_configs", [])
        for label in config.get("labels", {})
    }
    vm_log_labels.update(
        str(rule.get("target_label"))
        for job in promtail.get("scrape_configs", [])
        for rule in job.get("relabel_configs", [])
        if rule.get("target_label")
    )
    prom_cmd = json.loads(_run("docker", "inspect", "obs-prometheus"))[0]["Config"]["Cmd"]
    report = {
        "schema": "entity-baseline-vm-boundary/1",
        "probe_sha256": _hash(Path(__file__)),
        "config_sha256": {name: _hash(path) for name, path in CONFIGS.items()},
        "guard_sha256": _hash(Path("/usr/local/sbin/chaosgen-baseline-ingress-guard")),
        "guard_active": subprocess.run(
            ("sudo", "-n", "/usr/local/sbin/chaosgen-baseline-ingress-guard", "check"),
            capture_output=True, timeout=12, check=False,
        ).returncode == 0,
        "guard_service_active": _run("systemctl", "is-active", "chaosgen-baseline-ingress.service") == "active",
        "published_ports": {
            name: _bindings(name, ports) for name, ports in CONTAINERS.items()
        },
        "prometheus_scrape_targets": scrape_targets,
        "prometheus_remote_write_receiver": "--web.enable-remote-write-receiver" in prom_cmd,
        "otel_cluster_actions": cluster_actions,
        "loki_auth_enabled": bool(loaded["loki"].get("auth_enabled", True)),
        "vm_promtail_has_namespace_label": "namespace" in vm_log_labels,
        "tempo_remote_write_urls": sorted(
            str(item.get("url"))
            for item in tempo.get("metrics_generator", {}).get("storage", {}).get("remote_write", [])
        ),
    }
    report["scrape_ipv4"] = sorted({
        match
        for target in scrape_targets
        for match in re.findall(r"(?<![0-9.])(?:[0-9]{1,3}\.){3}[0-9]{1,3}", target)
    })
    return report


if __name__ == "__main__":
    print(json.dumps(probe(), sort_keys=True))
# --- END MODIFICATION ---
