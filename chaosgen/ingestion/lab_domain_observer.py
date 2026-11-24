"""Bounded source observer with injected, synthetic-only acquisition.

No credential discovery, HTTP client, subprocess, or live entry point. Operators
must separately review and authorize a source-side projector/transport before a
future live adapter can use this contract. Receipt hashes prove byte integrity.
"""

from __future__ import annotations

import copy
import re
import time
from pathlib import Path

from chaosgen.ingestion import lab_domain_bundle as b
from chaosgen.ingestion import lab_domain_source as s

MAX_BYTES = 2**20
TOTAL_BYTES = 8 * MAX_BYTES
MAX_READS = 64
REQUEST_SECONDS = 10
PASS_SECONDS = 120
FLAGS = ("web.enable-remote-write-receiver", "web.enable-lifecycle", "web.enable-admin-api")
KINDS = {
    "namespace",
    "deployment",
    "replicaset",
    "pod",
    "prometheus_series",
    "loki_series",
    "buildinfo",
    "flags",
    "vm_container"
}
ROOT = Path(__file__).resolve().parents[2]
CODE = (
    "chaosgen/ingestion/lab_domain_observer.py",
    "chaosgen/ingestion/lab_domain_source.py",
    "chaosgen/ingestion/lab_domain_bundle.py",
    "chaosgen/ingestion/lab_domain_metadata.py",
    "scripts/observe_lab_domain_source.py",
    "chaosgen/ingestion/lab_domain_contract.py",
    "chaosgen/ml/lab_domain_quality.py"
)
SELECTOR = re.compile(
    r'(?:[a-zA-Z_:][a-zA-Z0-9_:]*)?\{[a-zA-Z_][a-zA-Z0-9_]*="[A-Za-z0-9_.:/-]+"(?:,[a-zA-Z_][a-zA-Z0-9_]*="[A-Za-z0-9_.:/-]+")*\}\Z'
)


def code_closure():
    return {name: b.file_digest(ROOT / name) for name in CODE}


def closed(value, keys):
    if not isinstance(value, dict) or set(value) != set(keys):
        raise ValueError("Closed observer schema required")
    return value


def text(value, maximum=256):
    if (
        (
            not isinstance(value, str)
            or not value
            or len(value) > maximum
            or any(ord(c) < 32 for c in value)
        )
    ):
        raise ValueError("Bounded projected string required")
    return value


def nonnegative(value):
    if type(value) is not int or value < 0:
        raise ValueError("Nonnegative integer required")
    return value


def label_name(value):
    if (
        (
            not isinstance(value, str)
            or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value)
            or len(value) > 128
        )
    ):
        raise ValueError("Bounded label name required")
    return value


def metadata(raw, namespace, *, namespaced=True):
    result = {
        key: s.bounded_name(raw["metadata"][key]) for key in ("name", "uid", "resourceVersion")
    }
    if namespaced:
        result["namespace"] = s.bounded_name(raw["metadata"]["namespace"])
        if result["namespace"] != namespace:
            raise ValueError("Namespace binding mismatch")
    return result


def owner(raw, kind):
    owners = [x for x in raw["metadata"]["ownerReferences"] if x.get("controller") is True]
    if len(owners) != 1 or owners[0]["kind"] != kind:
        raise ValueError("Unique controller owner required")
    return {
        "name": s.bounded_name(owners[0]["name"]),
        "uid": s.bounded_name(owners[0]["uid"]),
        "kind": kind
    }


def project(kind, raw, *, namespace, allowed_labels=()):
    """Discard unapproved fields before hashing; raw objects are never retained.

    Kubernetes GET and flags responses can contain sensitive unprojected fields.
    This function is tested only with synthetic objects. Real-data policy may
    require the operator to project on the source before any transfer.
    """
    if kind not in KINDS or not isinstance(raw, dict):
        raise ValueError("Unknown projection kind")
    if kind in {"namespace", "deployment", "replicaset", "pod"}:
        expected_kind = {
            "namespace": "Namespace",
            "deployment": "Deployment",
            "replicaset": "ReplicaSet",
            "pod": "Pod"
        }[kind]
        if raw.get("kind") != expected_kind:
            raise ValueError("Kubernetes object kind mismatch")
        result = metadata(raw, namespace, namespaced=kind != "namespace")
        if kind == "namespace":
            if result["name"] != namespace:
                raise ValueError("Namespace anchor mismatch")
        if kind == "deployment":
            result["generation"] = nonnegative(raw["metadata"]["generation"])
            result["replicas"] = nonnegative(raw["spec"]["replicas"])
            containers = raw["spec"]["template"]["spec"]["containers"]
            if not isinstance(containers, list) or not 0 < len(containers) <= 32:
                raise ValueError("Bounded deployment containers required")
            result["containers"] = []
            for container in containers:
                resources = {
                    key: {unit: text(container["resources"][key][unit], 64) for unit in ("cpu", "memory")} for key in ("requests", "limits")
                }
                result["containers"].append(
                    {
                        "name": s.bounded_name(container["name"]),
                        "image": text(container["image"]),
                        "resources": resources
                    }
                )
            result["containers"].sort(key=lambda x: x["name"])
            if len({x["name"] for x in result["containers"]}) != len(containers):
                raise ValueError("Duplicate container identity")
        if kind in {"replicaset", "pod"}:
            result["owner"] = owner(raw, "Deployment" if kind == "replicaset" else "ReplicaSet")
        if kind == "pod":
            result["node"] = s.bounded_name(raw["spec"]["nodeName"])
            statuses = raw["status"]["containerStatuses"]
            if not isinstance(statuses, list) or not 0 < len(statuses) <= 32:
                raise ValueError("Bounded pod container statuses required")
            result["containers"] = []
            for status in statuses:
                if (
                    (
                        type(status["ready"]) is not bool
                        or not re.search(r"sha256:[0-9a-f]{64}\Z", text(status["imageID"]))
                    )
                ):
                    raise ValueError("Readiness and immutable image identity required")
                result["containers"].append(
                    {
                        "name": s.bounded_name(status["name"]),
                        "container_id": text(status["containerID"]),
                        "image_id": status["imageID"],
                        "ready": status["ready"],
                        "restarts": nonnegative(status["restartCount"])
                    }
                )
            result["containers"].sort(key=lambda x: x["name"])
            if len({x["name"] for x in result["containers"]}) != len(statuses):
                raise ValueError("Duplicate pod container identity")
    elif kind in {"prometheus_series", "loki_series"}:
        if raw.get("status") != "success" or raw.get("warnings"):
            raise ValueError("Successful complete series metadata required")
        labels = raw["data"]
        if not isinstance(labels, list) or not 0 < len(labels) <= 2048:
            raise ValueError("Bounded nonempty series inventory required")
        result = []
        for item in labels:
            if not isinstance(item, dict) or not item or set(item) - set(allowed_labels):
                raise ValueError("Series label outside allowlist")
            result.append({label_name(k): text(v) for k, v in item.items()})
        result.sort(key=b.canonical)
        if len({b.digest(x) for x in result}) != len(result):
            raise ValueError("Duplicate metadata series")
    elif kind in {"flags", "buildinfo"}:
        if raw.get("status") != "success":
            raise ValueError("Successful metadata response required")
        data = raw["data"]
        if kind == "flags":
            result = {}
            for key in FLAGS:
                value = data[key]
                if type(value) is bool:
                    result[key] = value
                elif value in ("true", "false") and isinstance(value, str):
                    result[key] = value == "true"
                else:
                    raise ValueError("Explicit boolean flag required")
        else:
            result = {key: text(data[key], 128) for key in ("version", "revision")}
    else:
        closed(raw, {"host", "name", "container_id", "image_digest", "configuration_sha256"})
        result = {key: text(raw[key]) for key in ("host", "name", "container_id")}
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", raw["image_digest"]):
            raise ValueError("Immutable VM image digest required")
        result["image_digest"] = raw["image_digest"]
        result["configuration_sha256"] = s.sha256(raw["configuration_sha256"])
    if len(b.canonical(result)) > MAX_BYTES:
        raise ValueError("Projection byte budget exceeded")
    return result


def request_for(entry, namespace, registration):
    closed(entry, {"name", "kind", "resource", "selector", "allowed_labels", "expected_sha256"})
    s.bounded_name(entry["name"])
    kind = entry["kind"]
    if kind not in KINDS:
        raise ValueError("Unknown read kind")
    s.sha256(entry["expected_sha256"])
    labels = entry["allowed_labels"]
    if not isinstance(labels, list) or len(labels) > 64 or len(set(labels)) != len(labels):
        raise ValueError("Closed label inventory required")
    for label in labels:
        label_name(label)
    if kind in {"prometheus_series", "loki_series"}:
        if (
            (
                entry["resource"] != ""
                or not isinstance(entry["selector"], str)
                or len(entry["selector"]) > 2048
                or not SELECTOR.fullmatch(entry["selector"])
            )
        ):
            raise ValueError("Exact finite equality selector required")
        if kind == "prometheus_series" and not entry["selector"].split("{", 1)[0]:
            raise ValueError("Named Prometheus metric required")
        if kind == "loki_series" and not entry["selector"].startswith("{"):
            raise ValueError("Loki label selector required")
        bound_labels = dict(re.findall(r'([a-zA-Z_][a-zA-Z0-9_]*)="([A-Za-z0-9_.:/-]+)"', entry["selector"]))
        if (
            (
                not set(bound_labels) <= set(labels)
                or (kind == "loki_series" and bound_labels.get("namespace") != namespace)
            )
        ):
            raise ValueError("Selector source/label binding required")
        return {
            "method": "GET",
            "service": "prometheus" if kind == "prometheus_series" else "loki",
            "path": "/api/v1/series" if kind == "prometheus_series" else "/loki/api/v1/series",
            "params": {
                "match[]": entry["selector"],
                "start": registration["support_start"],
                "end": registration["support_end"]
            }
        }
    if entry["selector"] != "" or labels:
        raise ValueError("Unexpected selector or labels")
    if kind in {"flags", "buildinfo"}:
        if entry["resource"] != "":
            raise ValueError("Unexpected resource")
        return {
            "method": "GET",
            "service": "prometheus",
            "path": "/api/v1/status/" + kind,
            "params": {}
        }
    name = s.bounded_name(entry["resource"])
    if kind == "vm_container":
        return {
            "method": "READ_FIXED",
            "service": "operator",
            "reader": "named-container-metadata/1",
            "resource": name
        }
    if kind == "namespace":
        path = "/api/v1/namespaces/" + name
    else:
        prefix = "/api/v1/" if kind == "pod" else "/apis/apps/v1/"
        plural = {"pod": "pods", "deployment": "deployments", "replicaset": "replicasets"}[kind]
        path = prefix + f"namespaces/{namespace}/{plural}/{name}"
    return {"method": "GET", "service": "kubernetes", "path": path, "params": {}}


def admit(registration, catalogue, plan, review, approval, hashes, *, now, phase, primary, backup):
    if registration.get("context") != "fixture":
        raise PermissionError("Live observer transport is not implemented or authorized")
    objects = {
        "registration": registration,
        "catalogue": catalogue,
        "plan": plan,
        "review": review,
        "approval": approval
    }
    closed(hashes, objects)
    for key, value in objects.items():
        if len(b.canonical(value)) > MAX_BYTES or b.digest(value) != s.sha256(hashes[key]):
            raise ValueError("Observer immutable input hash/budget mismatch")
    b.validate_registration(registration, hashes["registration"])
    s.validate_core(registration["source_proof"])
    if (
        (
            catalogue.get("schema") != "lab-domain-query-catalogue/1"
            or catalogue.get("provenance") != "synthetic_fixture"
            or catalogue.get("queries") != registration["queries"]
        )
    ):
        raise ValueError("Bound registered query catalogue required")
    closed(plan, {"schema", "provenance", "reads"})
    if plan["schema"] != "lab-domain-observer-plan/1" or plan["provenance"] != "synthetic_fixture":
        raise PermissionError("Explicit synthetic plan required")
    reads = plan["reads"]
    if (
        (
            not isinstance(reads, list)
            or not 0 < len(reads) <= MAX_READS // 2
            or len({x["name"] for x in reads}) != len(reads)
        )
    ):
        raise ValueError("Bounded unique read inventory required")
    kinds = {x["kind"] for x in reads}
    if (
        (
            not {
                "namespace",
                "deployment",
                "replicaset",
                "pod",
                "prometheus_series",
                "loki_series",
                "buildinfo",
                "flags",
                "vm_container"
            } <= kinds
        )
    ):
        raise ValueError("Incomplete source read inventory")
    requests = [
        request_for(entry, registration["source_proof"]["namespace"], registration) for entry in reads
    ]
    if len({b.digest(x) for x in requests}) != len(requests):
        raise ValueError("Duplicate source request")
    closed(
        review,
        {
            "schema",
            "provenance",
            "configuration_evidence",
            "native_http_unsampled",
            "source_fingerprint",
            "cluster_fingerprint",
            "http_source",
            "pipeline_labels",
            "explanation"
        }
    )
    if (
        (
            review["schema"] != "lab-domain-observer-semantic-review/1"
            or review["provenance"] != "synthetic_fixture"
            or review["native_http_unsampled"] is not True
        )
    ):
        raise PermissionError("Independent semantic review required; hashes alone are insufficient")
    text(review["explanation"], 2048)
    s.bounded_name(review["cluster_fingerprint"])
    references = review["configuration_evidence"]
    if (
        (
            not isinstance(references, list)
            or not 0 < len(references) <= 64
            or len({x["name"] for x in references}) != len(references)
        )
    ):
        raise ValueError("Bounded unique configuration reviews required")
    for ref in references:
        closed(ref, {"name", "sha256"})
        s.bounded_name(ref["name"])
        s.sha256(ref["sha256"])
    fields = {
        "schema",
        "provenance",
        "action",
        "owner_confirmed",
        "run_id",
        "challenge",
        "phase",
        "registration_sha256",
        "catalogue_sha256",
        "plan_sha256",
        "review_sha256",
        "code_sha256",
        "approved_at",
        "expires_at",
        "output_roots"
    }
    closed(approval, fields)
    if (
        (
            approval["schema"] != "lab-domain-observer-approval/1"
            or approval["provenance"] != "synthetic_fixture"
            or approval["action"] != "observe_fixture"
            or approval["owner_confirmed"] is not True
        )
    ):
        raise PermissionError("Explicit observer fixture approval required")
    if phase not in {"before", "after"} or approval["phase"] != phase:
        raise ValueError("Observer phase mismatch")
    s.bounded_name(approval["run_id"])
    s.bounded_name(approval["challenge"])
    for key in ("registration", "catalogue", "plan", "review"):
        if approval[key + "_sha256"] != hashes[key]:
            raise ValueError("Observer approval binding mismatch")
    if approval["code_sha256"] != code_closure():
        raise ValueError("Observer code closure mismatch")
    if (
        (
            not registration["approved_at"] <= s.timestamp(approval["approved_at"]) <= s.timestamp(now) <= s.timestamp(approval["expires_at"])
        )
    ):
        raise PermissionError("Backdated or expired observer approval")
    roots = b.validate_roots(registration, primary, backup)
    if approval["output_roots"] != {"primary": str(roots[0]), "backup": str(roots[1])}:
        raise ValueError("Observer output root binding mismatch")
    if (
        (
            any(
                x["matched_owner_slots"] != 0 for x in registration["source_proof"]["ownership"].values()
            )
        )
    ):
        raise ValueError("Metadata pass cannot attest historical owner slots; register zero")
    return requests


def reconstruct(registration, review, entries, projections):
    """Construct UID proof from acquired projections, then compare registration."""
    by_kind = {kind: {} for kind in KINDS}
    for entry, value in zip(entries, projections):
        by_kind[entry["kind"]][entry["resource"] or entry["name"]] = value
    identities = {}
    namespace = registration["source_proof"]["namespace"]
    for name, deployment in by_kind["deployment"].items():
        identities[name] = {
            "entity_uid": deployment["uid"],
            "namespace": namespace,
            "kind": "Deployment",
            "cluster_fingerprint": review["cluster_fingerprint"],
            "source_fingerprint": review["source_fingerprint"],
            "entity_key": f"{namespace}/Deployment/{name}/{deployment['uid']}"
        }
    ownership = {}
    for name, pod in by_kind["pod"].items():
        replica = by_kind["replicaset"].get(pod["owner"]["name"])
        if not replica or replica["uid"] != pod["owner"]["uid"]:
            raise ValueError("Pod ReplicaSet UID binding mismatch")
        deployment = by_kind["deployment"].get(replica["owner"]["name"])
        if not deployment or deployment["uid"] != replica["owner"]["uid"]:
            raise ValueError("ReplicaSet Deployment UID binding mismatch")
        if {x["name"] for x in pod["containers"]} != {x["name"] for x in deployment["containers"]}:
            raise ValueError("Pod deployment container inventory mismatch")
        ownership[name] = {
            "deployment": deployment["name"],
            "matched_owner_slots": 0,
            "binding": {
                "pod_uid": pod["uid"],
                "replicaset": replica["name"],
                "replicaset_uid": replica["uid"],
                "deployment_uid": deployment["uid"]
            }
        }
    configurations = {x["sha256"] for x in review["configuration_evidence"]}
    if {x["configuration_sha256"] for x in by_kind["vm_container"].values()} != configurations:
        raise ValueError("Observed VM configuration differs from semantic review")
    series = [series for values in by_kind["prometheus_series"].values() for series in values]
    for labels in (review["http_source"]["labels"], review["pipeline_labels"]):
        if not any(all(value.get(k) == v for k, v in labels.items()) for value in series):
            raise ValueError("Observed series source labels missing")
    proof = {
        "namespace": namespace,
        "source_fingerprint": review["source_fingerprint"],
        "ownership": ownership,
        "identity_metadata": identities,
        "native_http_unsampled": review["native_http_unsampled"],
        "http_source": copy.deepcopy(review["http_source"]),
        "pipeline_labels": copy.deepcopy(review["pipeline_labels"])
    }
    s.validate_core(proof)
    if proof != registration["source_proof"]:
        raise ValueError("Observed source identity differs from registration")
    return proof


def observe_fixture(
    registration,
    catalogue,
    plan,
    review,
    approval,
    hashes,
    primary,
    backup,
    *,
    transport,
    phase,
    earliest,
    latest,
    clock=time.time,
    monotonic=time.monotonic,
    previous=None
):
    """Two sequential passes, no retries; failures preserve sanitized evidence.

    Injected transport must enforce its timeout itself. Post-return budget checks
    detect overruns but cannot interrupt a hung transport. No hard live deadline
    is claimed; a real transport remains a separately reviewed implementation.
    """
    started = s.timestamp(clock())
    requests = admit(
        registration,
        catalogue,
        plan,
        review,
        approval,
        hashes,
        now=started,
        phase=phase,
        primary=primary,
        backup=backup
    )
    earliest, latest = s.timestamp(earliest), s.timestamp(latest)
    if not earliest <= started <= latest:
        raise ValueError("Observer capture time outside admitted bounds")
    if phase == "after":
        if previous is None:
            raise ValueError("Independent before receipt required")
        verify_result(previous)
        if (
            (
                any(
                    previous["bindings"][key] != hashes[key] for key in ("registration", "catalogue", "plan", "review")
                )
            )
        ):
            raise ValueError("Before/after observer immutable inputs differ")
        s.validate_observation(
            previous["observation"],
            registration,
            phase="before",
            run_id=approval["run_id"],
            challenge=approval["challenge"],
            earliest=registration["approved_at"],
            latest=started
        )
        if started <= previous["observation"]["captured_at"]:
            raise ValueError("Nonfresh after observation")
    elif previous is not None:
        raise ValueError("Unexpected previous observation")
    primary, backup = b.validate_roots(registration, primary, backup)
    marker = f"observer-{phase}-claim.json"
    if (primary / marker).exists() or (backup / marker).exists():
        raise PermissionError("Observer attempt already claimed; no automatic reacquisition")
    b.mirrored_write(
        primary,
        backup,
        marker,
        {
            "schema": "lab-domain-observer-claim/1",
            "approval_sha256": hashes["approval"],
            "started_at": started
        }
    )
    deadline = monotonic() + PASS_SECONDS
    receipts, first, total = [], [], 0
    try:
        for pass_index in range(2):
            for index, (entry, request) in enumerate(zip(plan["reads"], requests)):
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise TimeoutError("Observer pass deadline")
                read_start = s.timestamp(clock())
                if not started <= read_start <= min(latest, approval["expires_at"]):
                    raise PermissionError("Observer expired or clock regressed")
                tick = monotonic()
                raw = transport(
                    copy.deepcopy(request),
                    timeout=min(REQUEST_SECONDS, remaining),
                    maximum_bytes=MAX_BYTES
                )
                read_end = s.timestamp(clock())
                if monotonic() - tick > REQUEST_SECONDS or monotonic() > deadline:
                    raise TimeoutError("Observer request/pass budget")
                if not read_start <= read_end <= min(latest, approval["expires_at"]):
                    raise PermissionError("Observer expired or clock regressed")
                projected = project(
                    entry["kind"],
                    raw,
                    namespace=registration["source_proof"]["namespace"],
                    allowed_labels=entry["allowed_labels"]
                )
                del raw
                if entry["kind"] in {"prometheus_series", "loki_series"}:
                    selector = entry["selector"]
                    selected = dict(re.findall(r'([a-zA-Z_][a-zA-Z0-9_]*)="([A-Za-z0-9_.:/-]+)"', selector))
                    if entry["kind"] == "prometheus_series":
                        selected["__name__"] = selector.split("{", 1)[0]
                    if ((any(any(item.get(k) != v for k, v in selected.items()) for item in projected))):
                        raise ValueError("Series response differs from exact selector")
                total += len(b.canonical(projected))
                if total > TOTAL_BYTES:
                    raise ValueError("Observer total byte budget")
                if b.digest(projected) != entry["expected_sha256"]:
                    raise ValueError("Observed projection differs from pinned source")
                if (
                    (
                        entry["kind"] in {"namespace", "deployment", "replicaset", "pod", "vm_container"}
                        and projected["name"] != entry["resource"]
                    )
                ):
                    raise ValueError("Named resource response mismatch")
                if pass_index == 0:
                    first.append(projected)
                elif first[index] != projected:
                    raise ValueError("Source drift during observer pass")
                receipt = {
                    "name": entry["name"],
                    "pass": pass_index,
                    "phase": phase,
                    "run_id": approval["run_id"],
                    "challenge": approval["challenge"],
                    "registration_sha256": hashes["registration"],
                    "request": request,
                    "read_start": read_start,
                    "read_end": read_end,
                    "projection": projected
                }
                receipts.append(receipt)
        proof = reconstruct(registration, review, plan["reads"], first)
        captured = s.timestamp(clock())
        if (
            (
                not receipts[-1]["read_end"] <= captured <= min(latest, approval["expires_at"])
                or monotonic() > deadline
            )
        ):
            raise PermissionError("Observer finalization expired")
        envelope = {
            "schema": s.SCHEMA,
            "phase": phase,
            "window_id": registration["window_id"],
            "run_id": approval["run_id"],
            "registration_sha256": hashes["registration"],
            "window": {"start": registration["support_start"], "end": registration["support_end"]},
            "challenge": approval["challenge"],
            "captured_at": captured,
            "proof": proof,
            "configuration_evidence": copy.deepcopy(review["configuration_evidence"]),
            "observations": [
                {
                    "name": f"{x['name']}-{x['pass']}",
                    "sha256": b.digest(x),
                    "observed_at": x["read_end"]
                } for x in receipts
            ]
        }
        s.validate_observation(
            envelope,
            registration,
            phase=phase,
            run_id=approval["run_id"],
            challenge=approval["challenge"],
            earliest=earliest,
            latest=latest
        )
        result = {
            "schema": "lab-domain-observer-result/1",
            "provenance": "synthetic_fixture",
            "observation": envelope,
            "receipts": receipts,
            "bindings": copy.deepcopy(hashes),
            "previous_result_sha256": b.digest(previous) if previous is not None else None,
            "live_proof": False,
            "live_adapters_implemented": False,
            "fit_certified": False,
            "scoring_allowed": False
        }
        verify_result(result)
        b.mirrored_write(primary, backup, f"observer-{phase}-result.json", result)
        b.mirrored_write(primary, backup, f"observer-{phase}-observation.json", envelope)
        return result
    except Exception as exc:
        # Never echo exception text or arbitrary transport data. A missing mirror
        # after disk failure is a visible failure, not a successful observation.
        b.mirrored_write(
            primary,
            backup,
            f"observer-{phase}-failure.json",
            {
                "schema": "lab-domain-observer-failure/1",
                "phase": phase,
                "approval_sha256": hashes["approval"],
                "completed_reads": len(receipts),
                "error_type": type(exc).__name__,
                "live_proof": False
            }
        )
        raise


def verify_result(result):
    closed(
        result,
        {
            "schema",
            "provenance",
            "observation",
            "receipts",
            "bindings",
            "previous_result_sha256",
            "live_proof",
            "live_adapters_implemented",
            "fit_certified",
            "scoring_allowed"
        }
    )
    if (
        (
            result["schema"] != "lab-domain-observer-result/1"
            or result["provenance"] != "synthetic_fixture"
            or any(
                result[x] is not False for x in ("live_proof", "live_adapters_implemented", "fit_certified", "scoring_allowed")
            )
        )
    ):
        raise ValueError("Synthetic-only observer result required")
    receipts = result["receipts"]
    envelope = result["observation"]
    closed(result["bindings"], {"registration", "catalogue", "plan", "review", "approval"})
    for value in result["bindings"].values():
        s.sha256(value)
    if envelope["phase"] == "before":
        if result["previous_result_sha256"] is not None:
            raise ValueError("Unexpected before observation ancestry")
    elif envelope["phase"] == "after":
        s.sha256(result["previous_result_sha256"])
    else:
        raise ValueError("Invalid observer result phase")
    if (
        (
            not isinstance(receipts, list)
            or not 0 < len(receipts) <= MAX_READS
            or len(receipts) % 2
            or len(receipts) != len(envelope["observations"])
        )
    ):
        raise ValueError("Complete observation receipts required")
    count = len(receipts) // 2
    names = set()
    for index, (receipt, ref) in enumerate(zip(receipts, envelope["observations"])):
        closed(
            receipt,
            {
                "name",
                "pass",
                "phase",
                "run_id",
                "challenge",
                "registration_sha256",
                "request",
                "read_start",
                "read_end",
                "projection"
            }
        )
        s.bounded_name(receipt["name"])
        if (
            (
                receipt["pass"] != index // count
                or not s.timestamp(receipt["read_start"]) <= s.timestamp(receipt["read_end"]) <= s.timestamp(envelope["captured_at"])
            )
        ):
            raise ValueError("Invalid receipt pass/time order")
        if index < count:
            if receipt["name"] in names:
                raise ValueError("Duplicate receipt resource")
            names.add(receipt["name"])
        elif any(
            receipt[key] != receipts[index - count][key] for key in ("name", "request", "projection")
        ):
            raise ValueError("Source drift between receipt passes")
        if (
            (
                b.digest(receipt) != ref["sha256"]
                or receipt["read_end"] != ref["observed_at"]
                or ref["name"] != f"{receipt['name']}-{receipt['pass']}"
                or receipt["phase"] != envelope["phase"]
                or receipt["run_id"] != envelope["run_id"]
                or receipt["challenge"] != envelope["challenge"]
                or receipt["registration_sha256"] != envelope["registration_sha256"]
            )
        ):
            raise ValueError("Tampered or rebound observation receipt")
    if len(b.canonical(envelope)) > MAX_BYTES or len(b.canonical(result)) > TOTAL_BYTES + MAX_BYTES:
        raise ValueError("Observer result byte budget")
    return result
