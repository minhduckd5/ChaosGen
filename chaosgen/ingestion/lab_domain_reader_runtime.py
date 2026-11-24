"""Operator-only acquisition. AI validation supplies fabricated I/O callbacks.

No retry, SSH, ambient kubeconfig, auth plugin, proxy, redirect or raw retention.
This module grants no collection authority; the operator needs separate approval.
"""
from __future__ import annotations

import base64
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.parse
import urllib.request

from chaosgen.ingestion import lab_domain_bundle as b
from chaosgen.ingestion import lab_domain_observer as o
from chaosgen.ingestion import lab_domain_read_policy as p
from chaosgen.ingestion import lab_domain_reader_deadline as d
from chaosgen.ingestion import lab_domain_source as s
from chaosgen.ingestion import lab_domain_vm_reader as v

SCHEMA = "lab-domain-operator-projection/1"
VM_SCHEMA = "lab-domain-vm-operator-projection/1"
CODE = (*p.CODE, "chaosgen/ingestion/lab_domain_vm_reader.py",
        "chaosgen/ingestion/lab_domain_reader_deadline.py", "chaosgen/ingestion/lab_domain_reader_runtime.py",
        "scripts/lab_domain_reader_worker.py", "scripts/read_lab_domain_metadata.py", "scripts/read_lab_vm_metadata.py")


class CollectionFailure(ValueError):
    def __init__(self, evidence):
        super().__init__("Operator read rejected; partial sanitized receipts retained")
        self.evidence = evidence


def failure_document(binding, reference, receipts, error):
    result = {"schema": "lab-domain-operator-read-failure/1", "provenance": p.PROVENANCE,
              "run_id": binding["run_id"], "phase": binding["phase"], "challenge": binding["challenge"],
              "input_sha256": reference, "code_sha256": code_hashes(), "receipts": receipts,
              "reason": error.reason if isinstance(error, d.DeadlineFailure) else "read_rejected",
              "execution_success": False, "capture_authorized": False, "scoring_allowed": False}
    if isinstance(error, d.DeadlineFailure): result["deadline"] = error.evidence
    return result


def code_hashes():
    names = set(CODE) | {path.relative_to(p.ROOT).as_posix() for path in (p.ROOT / "chaosgen").rglob("*.py")}
    return {name: b.file_digest(p.ROOT / name) for name in sorted(names)}


def bounded_file(path, maximum=o.MAX_BYTES, *, nofollow=False):
    path = Path(path)
    if not path.is_absolute() or (nofollow and path.is_symlink()):
        raise ValueError("Explicit regular operator-local reference required")
    flags = os.O_RDONLY | (getattr(os, "O_NOFOLLOW", 0) if nofollow else 0)
    descriptor = os.open(path, flags)
    with os.fdopen(descriptor, "rb") as handle:
        import stat
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise ValueError("Regular operator-local input required")
        value = handle.read(maximum + 1)
    if not value or len(value) > maximum:
        raise ValueError("Operator-local input byte limit")
    return value


def pinned_binary(path, expected, name):
    s.sha256(expected)
    if Path(path).name.lower() not in {name, name + ".exe"}:
        raise ValueError("Exact named reader binary required")
    payload = bounded_file(path, 128 * 2**20)
    if hashlib.sha256(payload).hexdigest() != expected:
        raise ValueError("Reader binary identity mismatch")


def validate_kubeconfig(plan, payload):
    """An explicit JSON kubeconfig with embedded credentials, one context, no plugins.

    Credentials are handled only inside the operator process and never returned.
    Standard YAML/exec/cloud credential configs require owner preparation first.
    """
    config = p.parse_raw(payload)
    allowed = {"apiVersion", "kind", "clusters", "contexts", "users", "current-context", "preferences"}
    if not isinstance(config, dict) or set(config) - allowed or config.get("apiVersion") != "v1" or config.get("kind") != "Config" or config.get("preferences", {}) != {} or config.get("current-context") != plan["context"]:
        raise ValueError("Closed single-context JSON kubeconfig required")
    for key in ("clusters", "contexts", "users"):
        if not isinstance(config.get(key), list) or len(config[key]) != 1:
            raise ValueError("Single explicit cluster/context/user required")
    cluster = o.closed(config["clusters"][0], {"name", "cluster"})
    context = o.closed(config["contexts"][0], {"name", "context"})
    user = o.closed(config["users"][0], {"name", "user"})
    if context["name"] != plan["context"] or not isinstance(context["context"], dict) or set(context["context"]) - {"cluster", "user", "namespace"} or context["context"].get("cluster") != cluster["name"] or context["context"].get("user") != user["name"] or context["context"].get("namespace", plan["namespace"]) != plan["namespace"]:
        raise ValueError("Explicit namespace/cluster/user binding required")
    state = o.closed(cluster["cluster"], {"server", "certificate-authority-data"})
    if state["server"] != p.API_SERVER:
        raise ValueError("Exact TLS API identity required")
    credentials = user["user"]
    if not isinstance(credentials, dict) or set(credentials) not in ({"token"}, {"client-certificate-data", "client-key-data"}):
        raise ValueError("Embedded token/certificate only; plugins forbidden")
    if "token" in credentials:
        o.text(credentials["token"], 65536)
    for value in [state["certificate-authority-data"], *[value for key, value in credentials.items() if key.endswith("-data")]]:
        if not isinstance(value, str) or not value or len(value) > 262144:
            raise ValueError("Bounded embedded certificate data required")
        try:
            if not base64.b64decode(value, validate=True):
                raise ValueError()
        except ValueError:
            raise ValueError("Invalid embedded certificate data") from None


def bounded_process(argv):
    """Runs inside the assigned worker job/group; outer supervisor owns deadline."""
    if getattr(sys, "_repository_synthetic_guard", False):
        raise PermissionError("Real process acquisition forbidden in synthetic runner")
    environment = {key: os.environ[key] for key in ("SystemRoot", "WINDIR", "COMSPEC", "PATHEXT") if key in os.environ}
    process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               shell=False, close_fds=True, env=environment,
                               creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    try:
        payload = process.stdout.read(o.MAX_BYTES + 1)
        if len(payload) > o.MAX_BYTES:
            raise ValueError("Raw response byte limit")
        if process.wait() != 0:
            raise ValueError("Fixed reader command rejected")
        return payload
    finally:
        if process.poll() is None:
            process.kill()
        process.wait(); process.stdout.close()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, file, code, message, headers, url):
        raise ValueError("Reader redirect forbidden")


def bounded_http(request, endpoints):
    if getattr(sys, "_repository_synthetic_guard", False):
        raise PermissionError("Real HTTP acquisition forbidden in synthetic runner")
    if request["method"] != "GET" or endpoints != p.ENDPOINTS:
        raise ValueError("Fixed metadata GET required")
    url = endpoints[request["service"]] + request["path"]
    if request["params"]:
        url += "?" + urllib.parse.urlencode(request["params"])
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with opener.open(urllib.request.Request(url, method="GET", headers={"Accept": "application/json"}), timeout=o.REQUEST_SECONDS) as response:
        if response.status != 200 or response.geturl() != url:
            raise ValueError("Exact successful metadata response required")
        payload = response.read(o.MAX_BYTES + 1)
    if len(payload) > o.MAX_BYTES:
        raise ValueError("Raw HTTP response byte limit")
    return payload


def acquire_one(packet, *, process_reader=None, http_reader=None, file_reader=None, binary_check=None):
    if getattr(sys, "_repository_synthetic_guard", False) and any(value is None for value in (process_reader, http_reader, file_reader, binary_check)):
        raise PermissionError("Real acquisition forbidden in synthetic runner")
    process_reader = process_reader or bounded_process; http_reader = http_reader or bounded_http
    file_reader = file_reader or bounded_file; binary_check = binary_check or pinned_binary
    if packet["code_sha256"] != code_hashes():
        raise ValueError("Reader code closure mismatch")
    count = 0
    def read(argv):
        nonlocal count
        value = process_reader(argv)
        if not isinstance(value, bytes) or len(value) > o.MAX_BYTES:
            raise ValueError("Raw command response limit")
        count += len(value); return value
    if packet["mode"] == "metadata":
        plan, entry = packet["plan"], packet["entry"]
        p.planned_requests(plan)
        if entry not in plan["reads"]:
            raise ValueError("Unregistered worker read")
        request = p.request_for(entry, plan)
        if request["service"] == "kubernetes":
            credentials = file_reader(packet["kubeconfig"])
            if hashlib.sha256(credentials).hexdigest() != packet["kubeconfig_sha256"]:
                raise ValueError("Explicit credential input changed")
            validate_kubeconfig(plan, credentials)
            binary_check(packet["kubectl"], packet["kubectl_sha256"], "kubectl")
            raw = read(p.kubectl_argv(plan, entry, binary=packet["kubectl"], kubeconfig=packet["kubeconfig"]))
            if file_reader(packet["kubeconfig"]) != credentials:
                raise ValueError("Credential input changed during read")
            binary_check(packet["kubectl"], packet["kubectl_sha256"], "kubectl")
        else:
            raw = http_reader(request, plan["endpoints"])
            if not isinstance(raw, bytes) or len(raw) > o.MAX_BYTES:
                raise ValueError("Raw HTTP response limit")
            count += len(raw)
        value = p.project_response(plan, entry, raw)
    elif packet["mode"] == "vm":
        spec = v.validate_spec(packet["spec"])
        binary_check(spec["docker_binary"], spec["docker_sha256"], "docker")
        before = read(v.docker_argv(spec, "container")); identity = v.snapshot(spec, before)
        image = read(v.docker_argv(spec, "image", image_id=identity["image_id"]))
        configuration = file_reader(spec["config_host_path"], nofollow=True); count += len(configuration)
        after = read(v.docker_argv(spec, "container"))
        verified_configuration = file_reader(spec["config_host_path"], nofollow=True); count += len(verified_configuration)
        if verified_configuration != configuration:
            raise ValueError("Configuration changed during read")
        binary_check(spec["docker_binary"], spec["docker_sha256"], "docker")
        value = v.project(spec, before, after, image, configuration)
    else:
        raise ValueError("Fixed worker mode required")
    if count > o.TOTAL_BYTES or packet["code_sha256"] != code_hashes():
        raise ValueError("Read budget/code changed")
    return {"value": value, "raw_bytes": count}


def worker_argv():
    return [sys.executable, "-I", "-S", str(p.ROOT / "scripts/lab_domain_reader_worker.py")]


def collect(plan, **kwargs):
    p.planned_requests(plan)
    receipts = []
    try:
        return _collect(plan, _receipts=receipts, **kwargs)
    except PermissionError:
        raise
    except (ValueError, TypeError, KeyError, OSError, d.DeadlineFailure) as error:
        raise CollectionFailure(failure_document(plan, b.digest(plan), receipts, error)) from None


def _collect(plan, *, local, dependencies, expected_code, operator_approval, supervisor=None, clock=time.time, monotonic=time.monotonic, _receipts):
    p.planned_requests(plan); s.bounded_name(operator_approval)
    o.closed(local, {"kubectl", "kubectl_sha256", "kubeconfig", "kubeconfig_sha256"})
    if len(plan["reads"]) * 2 + 10 > o.MAX_READS:
        raise ValueError("Reserve both VM passes within total read count")
    if expected_code != b.digest(code_hashes()):
        raise ValueError("Operator-reviewed code hash required")
    if getattr(sys, "_repository_synthetic_guard", False) and supervisor is None:
        raise PermissionError("Real reader execution forbidden in synthetic runner")
    supervisor = supervisor or d.supervise
    started = monotonic(); receipts = _receipts; total = 0
    for entry in plan["reads"]:
        budget = min(o.REQUEST_SECONDS, o.PASS_SECONDS - (monotonic() - started))
        if budget <= 0:
            raise ValueError("Pass deadline exhausted")
        captured = s.timestamp(clock())
        if not plan["support_start"] <= captured <= plan["support_end"]:
            raise ValueError("Reader outside admitted time window")
        packet = {"mode": "metadata", "plan": plan, "entry": entry, "code_sha256": code_hashes(), **local, "dependencies": dependencies}
        output, deadline = supervisor(worker_argv(), payload=b.canonical(packet), seconds=budget)
        result = o.closed(p.parse_raw(output), {"value", "raw_bytes"})
        if type(result["raw_bytes"]) is not int or not 0 <= result["raw_bytes"] <= o.MAX_BYTES:
            raise ValueError("Raw read budget rejected")
        total += result["raw_bytes"]
        ended = s.timestamp(clock())
        if ended < captured or ended > plan["support_end"] or monotonic() - started > o.PASS_SECONDS or total > o.TOTAL_BYTES:
            raise ValueError("Read window/pass byte deadline rejected")
        receipts.append({"name": entry["name"], "kind": entry["kind"], "request_sha256": b.digest(p.request_for(entry, plan)),
                         "started_at": captured, "ended_at": ended, "projection_sha256": b.digest(result["value"]),
                         "raw_bytes": result["raw_bytes"], "deadline": deadline, "value": result["value"]})
    result = {"schema": SCHEMA, "provenance": p.PROVENANCE, "plan_sha256": b.digest(plan), "code_sha256": code_hashes(),
              "run_id": plan["run_id"], "phase": plan["phase"], "challenge": plan["challenge"], "operator_approval": operator_approval,
              "receipts": receipts, "elapsed_seconds": monotonic() - started,
              "source_independently_authenticated": False, "capture_authorized": False, "scoring_allowed": False}
    if b.digest(result["code_sha256"]) != expected_code or len(b.canonical(result)) > o.TOTAL_BYTES:
        raise ValueError("Final code/output budget rejected")
    return result


def collect_vm(spec, binding, **kwargs):
    v.validate_spec(spec); o.closed(binding, {"run_id", "phase", "challenge", "support_start", "support_end"})
    for key in ("run_id", "challenge"):
        s.bounded_name(binding[key])
    start, end = s.timestamp(binding["support_start"]), s.timestamp(binding["support_end"])
    if binding["phase"] not in {"before", "after"} or not b.PROTECTED[-1][1] <= start < end or end - start > 86400:
        raise ValueError("Valid public VM binding required before failure retention")
    try:
        return _collect_vm(spec, binding, **kwargs)
    except PermissionError:
        raise
    except (ValueError, TypeError, KeyError, OSError, d.DeadlineFailure) as error:
        raise CollectionFailure(failure_document(binding, b.digest(spec), [], error)) from None


def _collect_vm(spec, binding, *, dependencies, expected_code, operator_approval, supervisor=None, clock=time.time):
    v.validate_spec(spec); o.closed(binding, {"run_id", "phase", "challenge", "support_start", "support_end"})
    for key in ("run_id", "challenge"):
        s.bounded_name(binding[key])
    if binding["phase"] not in {"before", "after"} or not b.PROTECTED[-1][1] <= s.timestamp(binding["support_start"]) < s.timestamp(binding["support_end"]) or binding["support_end"] - binding["support_start"] > 86400:
        raise ValueError("Post-holdout VM binding required")
    s.bounded_name(operator_approval)
    if b.digest(code_hashes()) != expected_code or (getattr(sys, "_repository_synthetic_guard", False) and supervisor is None):
        raise PermissionError("Reviewed operator-only VM execution required")
    captured = s.timestamp(clock())
    if not binding["support_start"] <= captured <= binding["support_end"]:
        raise ValueError("VM read outside admitted window")
    packet = {"mode": "vm", "spec": spec, "dependencies": dependencies, "code_sha256": code_hashes()}
    output, deadline = (supervisor or d.supervise)(worker_argv(), payload=b.canonical(packet), seconds=o.REQUEST_SECONDS)
    result = o.closed(p.parse_raw(output), {"value", "raw_bytes"}); ended = s.timestamp(clock())
    if not captured <= ended <= binding["support_end"] or type(result["raw_bytes"]) is not int or not 0 < result["raw_bytes"] <= 5 * o.MAX_BYTES or b.digest(code_hashes()) != expected_code:
        raise ValueError("VM output/time/code budget rejected")
    return {"schema": VM_SCHEMA, "provenance": p.PROVENANCE, "spec_sha256": b.digest(spec), "code_sha256": code_hashes(),
            **binding, "operator_approval": operator_approval, "started_at": captured, "ended_at": ended,
            "raw_bytes": result["raw_bytes"], "deadline": deadline, "projection": result["value"],
            "effective_loaded_config_verified": False, "source_independently_authenticated": False,
            "capture_authorized": False, "scoring_allowed": False}
