"""Fixed local VM metadata commands and pure, bounded projection.

The owner executes these locally on .220. Disk/mount identity does not prove the
running process loaded those configuration bytes. No SSH or runtime dispatch here.
"""
from __future__ import annotations

import hashlib
from pathlib import PurePosixPath
import re

from chaosgen.ingestion import lab_domain_bundle as b
from chaosgen.ingestion import lab_domain_observer as o
from chaosgen.ingestion import lab_domain_read_policy as p
from chaosgen.ingestion import lab_domain_source as s

SCHEMA = "lab-domain-vm-read-spec/1"
FIELDS = {"schema", "host", "name", "docker_binary", "docker_sha256", "config_host_path", "config_container_path"}
CONTAINER_FORMAT = ('{"id":{{json .Id}},"image_id":{{json .Image}},"mounts":['
                    '{{range $i,$m:=.Mounts}}{{if $i}},{{end}}'
                    '{"source":{{json $m.Source}},"destination":{{json $m.Destination}},'
                    '"type":{{json $m.Type}},"rw":{{$m.RW}}}{{end}}]}')
IMAGE_FORMAT = "{{json .RepoDigests}}"


def posix_reference(value, *, configuration=False):
    if not isinstance(value, str) or len(value) > 512 or any(ord(c) < 32 for c in value):
        raise ValueError("Bounded local VM reference required")
    path = PurePosixPath(value)
    if not path.is_absolute() or str(path) != value or ".." in path.parts:
        raise ValueError("Exact absolute VM reference required")
    if configuration and (path.suffix not in {".yaml", ".yml", ".json"}
                          or any(part.lower().startswith(".env") or part.lower() in {"secrets", ".ssh", ".kube", "backups"} for part in path.parts)):
        raise ValueError("Secret or unregistered configuration reference")
    return value


def validate_spec(spec):
    o.closed(spec, FIELDS)
    if spec["schema"] != SCHEMA or spec["host"] != "10.50.1.220":
        raise ValueError("Exact VM reader host/schema required")
    if not isinstance(spec["name"], str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", spec["name"]):
        raise ValueError("Fixed named container required")
    posix_reference(spec["docker_binary"])
    s.sha256(spec["docker_sha256"])
    posix_reference(spec["config_host_path"], configuration=True)
    posix_reference(spec["config_container_path"], configuration=True)
    return spec


def docker_argv(spec, kind, *, image_id=None):
    validate_spec(spec)
    prefix = [spec["docker_binary"], "--host", "unix:///var/run/docker.sock"]
    if kind == "container":
        return prefix + ["inspect", "--type", "container", "--format", CONTAINER_FORMAT, spec["name"]]
    if kind == "image" and isinstance(image_id, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", image_id):
        return prefix + ["inspect", "--type", "image", "--format", IMAGE_FORMAT, image_id]
    raise ValueError("Only fixed container/image inspect is admitted")


def snapshot(spec, payload):
    validate_spec(spec)
    value = o.closed(p.parse_raw(payload), {"id", "image_id", "mounts"})
    if not re.fullmatch(r"[0-9a-f]{64}", str(value["id"])) or not re.fullmatch(r"sha256:[0-9a-f]{64}", str(value["image_id"])):
        raise ValueError("Immutable container/image identity required")
    mounts = value["mounts"]
    if not isinstance(mounts, list) or not 0 < len(mounts) <= 64:
        raise ValueError("Bounded container mount inventory required")
    matched = []
    for mount in mounts:
        o.closed(mount, {"source", "destination", "type", "rw"})
        if type(mount["rw"]) is not bool:
            raise ValueError("Explicit mount read/write flag required")
        if mount["destination"] == spec["config_container_path"]:
            matched.append(mount)
    if len(matched) != 1 or matched[0] != {"source": spec["config_host_path"],
                                         "destination": spec["config_container_path"], "type": "bind", "rw": False}:
        raise ValueError("Exact read-only configuration bind mount required")
    return {"container_id": value["id"], "image_id": value["image_id"], "mount": matched[0]}


def project(spec, before, after, image_payload, configuration_bytes):
    left, right = snapshot(spec, before), snapshot(spec, after)
    if left != right:
        raise ValueError("VM container/image/mount changed during read")
    digests = p.parse_raw(image_payload)
    if not isinstance(digests, list) or not 0 < len(digests) <= 32:
        raise ValueError("Immutable repository digest inventory required")
    values = set()
    for value in digests:
        if not isinstance(value, str) or len(value) > 512:
            raise ValueError("Bounded repository image identity required")
        match = re.fullmatch(r"[A-Za-z0-9._:/-]+@(sha256:[0-9a-f]{64})", value)
        if not match:
            raise ValueError("Image tag is not immutable repository evidence")
        values.add(match[1])
    if len(values) != 1:
        raise ValueError("Ambiguous repository image identity")
    if not isinstance(configuration_bytes, bytes) or not 0 < len(configuration_bytes) <= o.MAX_BYTES:
        raise ValueError("Bounded nonempty configuration bytes required")
    value = {"host": spec["host"], "name": spec["name"], "container_id": left["container_id"],
             "image_digest": next(iter(values)), "configuration_sha256": hashlib.sha256(configuration_bytes).hexdigest()}
    o.project("vm_container", value, namespace="default")
    return value


def fixture_document(spec, raw):
    o.closed(raw, {"before", "after", "image", "configuration"})
    value = project(spec, b.canonical(raw["before"]), b.canonical(raw["after"]),
                    b.canonical(raw["image"]), raw["configuration"].encode("utf-8"))
    return {"schema": "lab-domain-vm-fixture-projection/1", "provenance": "synthetic_fixture",
            "spec_sha256": b.digest(spec), "projection": value, "live_proof": False,
            "effective_loaded_config_verified": False, "execution_authorized": False}
