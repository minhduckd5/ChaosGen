"""Closed v2 VM source pins for workstation metadata admission only.

Read reviewed local source bytes/constant literals, never execute the VM script.
Owner assertions do not authenticate the VM or certify its loaded configuration.
"""
from __future__ import annotations

import ast
import hashlib
import math

from chaosgen.ingestion import lab_domain_observer as o
from chaosgen.ingestion import lab_domain_read_policy as p
from chaosgen.ingestion import lab_domain_source as s

POLICY = "lab-domain-operator-import-policy/2"
VM_SCHEMA = "lab-domain-vm-operator-projection/2"
REFERENCE = "2548abea960c5a9e37f63edb02173bbb0b78f4f2ef3886b261df139e6afc0f6e"
EXTRA_VM_FIELDS = {"source_code", "delivery", "remote_elapsed_seconds", "python_version", "isolated", "no_site", "no_bytecode"}
SOURCE_FIELDS = {"script_sha256", "bootstrap_sha256", "worker_loader_sha256"}
READER_FIELDS = {"schema", "design_reference_sha256", "source_code", "delivery"}


def expected_reader():
    path = p.ROOT / "scripts/read_lab_vm_metadata_stdlib.py"
    with path.open("rb") as stream:
        source = stream.read(256 * 1024 + 1)
    if not 0 < len(source) <= 256 * 1024:
        raise ValueError("Bounded reviewed VM source required")
    values = {}
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in {"BOOTSTRAP", "WORKER_LOADER"}:
                    if target.id in values:
                        raise ValueError("Ambiguous bootstrap constant")
                    values[target.id] = ast.literal_eval(node.value)
    if set(values) != {"BOOTSTRAP", "WORKER_LOADER"} or any(not isinstance(value, str) for value in values.values()):
        raise ValueError("Fixed sealed bootstrap literals required")
    return {"schema": "lab-domain-vm-reader-pin/2", "design_reference_sha256": REFERENCE, "delivery": "ssh_stdin",
            "source_code": {"script_sha256": hashlib.sha256(source).hexdigest(),
                            "bootstrap_sha256": hashlib.sha256(values["BOOTSTRAP"].encode()).hexdigest(),
                            "worker_loader_sha256": hashlib.sha256(values["WORKER_LOADER"].encode()).hexdigest()}}


def validate(reader, vm):
    o.closed(reader, READER_FIELDS); o.closed(reader["source_code"], SOURCE_FIELDS); o.closed(vm["source_code"], SOURCE_FIELDS)
    for value in (reader["source_code"], vm["source_code"]):
        for digest in value.values(): s.sha256(digest)
    if reader != expected_reader() or vm["source_code"] != reader["source_code"] or vm["delivery"] != reader["delivery"]:
        raise ValueError("Reviewed script/bootstrap/delivery pin mismatch")
    version = vm["python_version"]
    if not isinstance(version, list) or len(version) != 3 or any(type(value) is not int or not 0 <= value <= 255 for value in version) or version[0] != 3 or not 10 <= version[1] <= 14:
        raise ValueError("Supported owner-declared Python version required")
    if any(vm[key] is not True for key in ("isolated", "no_site", "no_bytecode")) or vm["deadline"]["mechanism"] != "owned_process_group":
        raise ValueError("Isolated no-site/no-bytecode POSIX worker required")
    elapsed = vm["remote_elapsed_seconds"]
    if type(elapsed) not in {int, float} or not math.isfinite(elapsed) or not 0 <= elapsed <= 10 or vm["deadline"]["elapsed_seconds"] > elapsed or vm["deadline"]["deadline_seconds"] != 10:
        raise ValueError("End-to-end remote deadline evidence rejected")
    if s.timestamp(vm["ended_at"]) - s.timestamp(vm["started_at"]) > elapsed + 0.05:
        raise ValueError("VM wall duration exceeds remote evidence")
