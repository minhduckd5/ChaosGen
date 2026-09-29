"""Prepare pinned observability VM configuration without changing the running stack."""

from __future__ import annotations

import hashlib
from pathlib import Path


# --- START MODIFICATION ---
# Only the observed VM listener bindings and cluster resource action may change.
ROOT = Path(__file__).resolve().parents[1]
STAGING = ROOT / "scratch" / "baseline-vm-prepared"
VM_IPV4 = "10.50.1.220"


def _replace_once(text: str, old: str, new: str) -> str:
    count = text.count(old)
    if count != 1:
        raise ValueError(f"Expected exactly one match for {old!r}; found {count}")
    return text.replace(old, new, 1)


def _prepare_compose(text: str) -> str:
    for port in (9090, 3100):
        text = _replace_once(
            text,
            f'ports: ["{port}:{port}"]',
            f'# MODIFIED: Publish baseline telemetry on the pinned IPv4 interface only.\n'
            f'    ports: ["{VM_IPV4}:{port}:{port}"]',
        )
    for host_port, container_port in (
        (4317, 4317),
        (4318, 4318),
        (4319, 4317),
    ):
        text = _replace_once(
            text,
            f'      - "{host_port}:{container_port}"',
            f'      # MODIFIED: Disable unintended IPv6 publishing for baseline ingress.\n'
            f'      - "{VM_IPV4}:{host_port}:{container_port}"',
        )
    return text


def _prepare_collector(text: str) -> str:
    old = "      - key: cluster\n        value: onprem-vm\n        action: upsert"
    new = (
        "      # MODIFIED: Preserve the sender cluster attribute for provenance.\n"
        "      - key: cluster\n        value: onprem-vm\n        action: insert"
    )
    return _replace_once(text, old, new)


def _prepare_loki(text: str) -> str:
    return _replace_once(
        text,
        "  retention_period: 168h",
        "  # MODIFIED: Keep a full 168h baseline plus extraction margin.\n"
        "  retention_period: 336h",
    )


def main() -> None:
    outputs = (
        ("docker-compose.yml", "docker-compose.baseline.yml", _prepare_compose),
        ("collector.yaml", "collector.baseline.yaml", _prepare_collector),
        ("loki.yaml", "loki.baseline.yaml", _prepare_loki),
    )
    for source_name, output_name, transform in outputs:
        source = STAGING / source_name
        original = source.read_text(encoding="utf-8")
        prepared = transform(original)
        target = STAGING / output_name
        target.write_text(prepared, encoding="utf-8", newline="\n")
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        print(f"{output_name} sha256={digest}")


if __name__ == "__main__":
    main()
# --- END MODIFICATION ---
