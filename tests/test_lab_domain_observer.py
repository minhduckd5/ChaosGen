"""Source acquisition/projector tests use fabricated objects and temp mirrors."""

import copy
import json

import pytest

from chaosgen.ingestion import lab_domain_bundle as b
from chaosgen.ingestion import lab_domain_observer as o
from scripts.observe_lab_domain_source import main
from tests.test_lab_domain_runner import inputs


def fixture(tmp_path, phase="before"):
    registration, catalogue, _, _ = inputs()
    registration["source_proof"]["ownership"]["pod"]["matched_owner_slots"] = 0
    primary, backup = tmp_path / phase / "primary", tmp_path / phase / "backup"
    namespace = registration["source_proof"]["namespace"]

    def meta(name, uid):
        return {
            "name": name,
            "uid": uid,
            "namespace": namespace,
            "resourceVersion": "12",
            "generation": 1,
            "annotations": {"synthetic-secret": "DO-NOT-RETAIN"}
        }

    raw = {
        "namespace": {"kind": "Namespace", "metadata": meta(namespace, "nuid")},
        "deployment": {
            "kind": "Deployment",
            "metadata": meta("frontend", "duid"),
            "spec": {
                "replicas": 1,
                "template": {
                    "spec": {
                        "containers": [
                            {
                                "name": "app",
                                "image": "fixture-image:v1",
                                "resources": {
                                    "requests": {"cpu": "100m", "memory": "32Mi"},
                                    "limits": {"cpu": "200m", "memory": "64Mi"}
                                },
                                "env": [{"name": "TOKEN", "value": "DO-NOT-RETAIN"}]
                            }
                        ]
                    }
                }
            }
        },
        "replicaset": {
            "kind": "ReplicaSet",
            "metadata": {
                **meta("rs", "ruid"),
                "ownerReferences": [{"kind": "Deployment", "name": "frontend", "uid": "duid", "controller": True}]
            }
        },
        "pod": {
            "kind": "Pod",
            "metadata": {
                **meta("pod", "puid"),
                "ownerReferences": [{"kind": "ReplicaSet", "name": "rs", "uid": "ruid", "controller": True}]
            },
            "spec": {"nodeName": "worker1", "env": {"TOKEN": "DO-NOT-RETAIN"}},
            "status": {
                "containerStatuses": [
                    {
                        "name": "app",
                        "containerID": "containerd://fixture",
                        "imageID": "fixture@sha256:" + "f" * 64,
                        "ready": True,
                        "restartCount": 0
                    }
                ]
            }
        },
        "prometheus_series": {
            "status": "success",
            "data": [{"__name__": "otelcol_receiver_refused_metric_points", "job": "native-metrics"}]
        },
        "http_series": {"status": "success", "data": [{"__name__": "http_count", "service_name": "frontend"}]},
        "loki_series": {"status": "success", "data": [{"namespace": namespace, "app": "frontend"}]},
        "buildinfo": {"status": "success", "data": {"version": "fixture-1", "revision": "fixture-revision"}},
        "flags": {
            "status": "success",
            "data": {**dict.fromkeys(o.FLAGS, "true"), "web.config.file": "DO-NOT-RETAIN"}
        },
        "vm_container": {
            "host": "fixture-telemetry",
            "name": "collector",
            "container_id": "fixture-collector",
            "image_digest": "sha256:" + "e" * 64,
            "configuration_sha256": "a" * 64
        },
        }
    resources = {
        "namespace": namespace,
        "deployment": "frontend",
        "replicaset": "rs",
        "pod": "pod",
        "vm_container": "collector"
    }
    selectors = {
        "prometheus_series": 'otelcol_receiver_refused_metric_points{job="native-metrics"}',
        "http_series": 'http_count{service_name="frontend"}',
        "loki_series": '{namespace="default",app="frontend"}'
    }
    labels = {
        "prometheus_series": ["__name__", "job"],
        "http_series": ["__name__", "service_name"],
        "loki_series": ["namespace", "app"]
    }
    plan = {
        "schema": "lab-domain-observer-plan/1",
        "provenance": "synthetic_fixture",
        "reads": [
            {
                "name": kind,
                "kind": "prometheus_series" if kind == "http_series" else kind,
                "resource": resources.get(kind, ""),
                "selector": selectors.get(kind, ""),
                "allowed_labels": labels.get(kind, []),
                "expected_sha256": b.digest(
                    o.project(
                        "prometheus_series" if kind == "http_series" else kind,
                        data,
                        namespace=namespace,
                        allowed_labels=labels.get(kind, [])
                    )
                )
            } for kind,
            data in raw.items()
        ]
    }
    review = {
        "schema": "lab-domain-observer-semantic-review/1",
        "provenance": "synthetic_fixture",
        "configuration_evidence": [{"name": "native-pipeline", "sha256": "a" * 64}],
        "native_http_unsampled": True,
        "source_fingerprint": "source",
        "cluster_fingerprint": "cluster",
        "http_source": copy.deepcopy(registration["source_proof"]["http_source"]),
        "pipeline_labels": {"job": "native-metrics"},
        "explanation": "Fabricated reviewed native HTTP pipeline; not real configuration proof."
    }
    approval = {
        "schema": "lab-domain-observer-approval/1",
        "provenance": "synthetic_fixture",
        "action": "observe_fixture",
        "owner_confirmed": True,
        "run_id": "fixture-run",
        "challenge": "fixture-challenge",
        "phase": phase,
        "code_sha256": o.code_closure(),
        "approved_at": registration["approved_at"],
        "expires_at": registration["support_end"] + 1000,
        "output_roots": {"primary": str(primary.resolve()), "backup": str(backup.resolve())}
    }
    documents = {
        "registration": registration,
        "catalogue": catalogue,
        "plan": plan,
        "review": review,
        "approval": approval
    }
    for key in ("registration", "catalogue", "plan", "review"):
        approval[key + "_sha256"] = b.digest(documents[key])
    return documents, raw, primary, backup


def rebind(documents):
    for key in ("registration", "catalogue", "plan", "review"):
        documents["approval"][key + "_sha256"] = b.digest(documents[key])
    return {key: b.digest(value) for key, value in documents.items()}


def run(tmp_path, *, phase="before", mutation=None, transport=None, previous=None, monotonic=None):
    docs, raw, primary, backup = fixture(tmp_path, phase)
    if mutation:
        mutation(docs, raw)
    calls = []
    requests = [o.request_for(x, "default", docs["registration"]) for x in docs["plan"]["reads"]]

    def acquire(request, **limits):
        index = requests.index(request)
        calls.append((request, limits))
        return copy.deepcopy(raw[docs["plan"]["reads"][index]["name"]])

    stamp = docs["registration"]["support_end"] + (10 if phase == "before" else 30)
    ticks = iter(stamp + i * 0.001 for i in range(200))
    result = o.observe_fixture(
        **docs,
        hashes=rebind(docs),
        primary=primary,
        backup=backup,
        transport=transport
        or acquire,
        phase=phase,
        earliest=stamp,
        latest=stamp + 5,
        clock=lambda: next(ticks),
        monotonic=monotonic
        or (lambda: 0),
        previous=previous
    )
    return result, calls


def test_passes_reconstruct_proof_mirror_and_do_not_retain_sensitive_fields(tmp_path):
    result, calls = run(tmp_path)
    assert len(calls) == 20
    assert all(x[1] == {"timeout": 10, "maximum_bytes": o.MAX_BYTES} for x in calls)
    assert all(x[0]["method"] in {"GET", "READ_FIXED"} for x in calls)
    assert result["observation"]["proof"]["ownership"]["pod"]["matched_owner_slots"] == 0
    assert b"DO-NOT-RETAIN" not in b.canonical(result)
    assert b"web.config.file" not in b.canonical(result)
    assert result["live_proof"] is result["scoring_allowed"] is False
    assert (tmp_path / "before/primary/observer-before-result.json").read_bytes() == (tmp_path / "before/backup/observer-before-result.json").read_bytes()
    with pytest.raises(PermissionError, match="claimed"):
        run(tmp_path)


def test_after_reacquires_and_tampered_receipts_rejected(tmp_path):
    before, first = run(tmp_path)
    after, second = run(tmp_path, phase="after", previous=before)
    assert len(first) == len(second) == 20
    assert not {x["sha256"] for x in before["observation"]["observations"]} & {x["sha256"] for x in after["observation"]["observations"]}
    bad = copy.deepcopy(before)
    bad["receipts"][0]["projection"]["uid"] = "changed"
    with pytest.raises(ValueError, match="Tampered"):
        run(tmp_path / "tampered", phase="after", previous=bad)
    with pytest.raises(ValueError, match="before"):
        run(tmp_path / "missing", phase="after")


@pytest.mark.parametrize(
    "mutation",
    [
        lambda d,
        r: d["approval"].update(owner_confirmed=False),
        lambda d,
        r: d["approval"].update(expires_at=0),
        lambda d,
        r: d["approval"].update(approved_at=0),
        lambda d,
        r: d["approval"]["code_sha256"].update({o.CODE[0]: "c" * 64}),
        lambda d,
        r: d["review"].update(native_http_unsampled=False),
        lambda d,
        r: d["review"].update(explanation=""),
        lambda d,
        r: d["registration"].update(context="read_only_demo"),
        lambda d,
        r: d["registration"]["source_proof"]["ownership"]["pod"].update(matched_owner_slots=1),
        lambda d,
        r: d["plan"]["reads"][0].update(kind="status/config"),
        lambda d,
        r: d["plan"].update(reads=d["plan"]["reads"] * 4),
        lambda d,
        r: d["approval"].update(token="DO-NOT-RETAIN"),
        ]
)
def test_bad_admission_never_dispatches_or_writes(tmp_path, mutation):
    with pytest.raises((ValueError, PermissionError, KeyError)):
        run(tmp_path, mutation=mutation, transport=lambda *a, **k: pytest.fail("dispatch"))
    assert not (tmp_path / "before/primary").exists()


@pytest.mark.parametrize(
    "mutation",
    [
        lambda d,
        r: r["pod"]["metadata"].update(namespace="other"),
        lambda d,
        r: r["pod"]["metadata"].update(uid="wrong"),
        lambda d,
        r: r["pod"]["metadata"]["ownerReferences"][0].update(uid="wrong"),
        lambda d,
        r: r["pod"]["status"]["containerStatuses"][0].update(imageID="fixture:v1"),
        lambda d,
        r: r["pod"]["status"]["containerStatuses"][0].update(containerID="different"),
        lambda d,
        r: r["deployment"]["spec"]["template"]["spec"]["containers"][0]["resources"]["limits"].update(cpu="400m"),
        lambda d,
        r: r["vm_container"].update(configuration_sha256="d" * 64),
        lambda d,
        r: r["vm_container"].update(image_digest="fixture:v1"),
        lambda d,
        r: r["vm_container"].update(env={"TOKEN": "DO-NOT-RETAIN"}),
        lambda d,
        r: r["flags"]["data"].pop(o.FLAGS[0]),
        lambda d,
        r: r["flags"]["data"].update({o.FLAGS[0]: "1"}),
        lambda d,
        r: r["flags"].update(status="error"),
        lambda d,
        r: r["prometheus_series"]["data"][0].update(secret="DO-NOT-RETAIN"),
        lambda d,
        r: r["prometheus_series"].update(data=[]),
        lambda d,
        r: r["loki_series"].update(warnings=["partial"]),
        ]
)
def test_source_loss_drift_or_unknown_metadata_fails_closed(tmp_path, mutation):
    with pytest.raises((ValueError, PermissionError, KeyError)):
        run(tmp_path, mutation=mutation)
    primary = tmp_path / "before/primary"
    assert not (primary / "observer-before-observation.json").exists()
    failure = json.loads((primary / "observer-before-failure.json").read_bytes())
    assert b"DO-NOT-RETAIN" not in b.canonical(failure)


def test_timeout_once_and_failure_claim_prevents_reacquisition(tmp_path):
    calls = []

    def fail(*args, **kwargs):
        calls.append(1)
        raise TimeoutError("DO-NOT-RETAIN")

    with pytest.raises(TimeoutError):
        run(tmp_path, transport=fail)
    with pytest.raises(PermissionError, match="claimed"):
        run(tmp_path, transport=fail)
    assert calls == [1]
    assert b"DO-NOT-RETAIN" not in (tmp_path / "before/primary/observer-before-failure.json").read_bytes()


def test_deadline_and_total_budget(tmp_path, monkeypatch):
    ticks = iter([0, 121])
    with pytest.raises(TimeoutError):
        run(
            tmp_path / "deadline",
            monotonic=lambda: next(ticks),
            transport=lambda *a,
            **k: pytest.fail("dispatch")
        )
    monkeypatch.setattr(o, "TOTAL_BYTES", 1)
    with pytest.raises(ValueError, match="total byte"):
        run(tmp_path / "bytes")


@pytest.mark.parametrize("value", [True, False, "true", "false"])
def test_flags_boolean_projection(value):
    result = o.project(
        "flags",
        {
            "status": "success",
            "data": {**dict.fromkeys(o.FLAGS, value), "web.config.file": "DO-NOT-RETAIN"}
        },
        namespace="default"
    )
    assert set(result) == set(o.FLAGS)
    assert all(type(x) is bool for x in result.values())


def test_cli_bound_synthetic_files_and_no_live_mode(tmp_path, capsys):
    docs, raw, primary, backup = fixture(tmp_path)
    rebind(docs)
    args = ["fixture"]
    for name, document in docs.items():
        path = tmp_path / (name + ".json")
        path.write_bytes(b.canonical(document))
        args.extend(["--" + name, str(path), "--" + name + "-sha256", b.file_digest(path)])
    responses = {
        "schema": "lab-domain-observer-responses/1",
        "provenance": "synthetic_fixture",
        "responses": [
            {
                "request": o.request_for(entry, "default", docs["registration"]),
                "response": raw[entry["name"]]
            } for _ in range(2) for entry in docs["plan"]["reads"]
        ]
    }
    path = tmp_path / "responses.json"
    path.write_bytes(b.canonical(responses))
    stamp = docs["registration"]["support_end"] + 10
    args.extend(
        [
            "--responses",
            str(path),
            "--responses-sha256",
            b.file_digest(path),
            "--primary",
            str(primary),
            "--backup",
            str(backup),
            "--phase",
            "before",
            "--earliest",
            str(stamp),
            "--latest",
            str(stamp + 5),
            "--fixture-clock",
            str(stamp)
        ]
    )
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)["live_proof"] is False
    assert main(args) == 2
    assert "rejected" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        main(["live"])


def test_independent_second_pass_drift_and_no_retry(tmp_path):
    docs, raw, primary, backup = fixture(tmp_path)
    requests = [o.request_for(x, "default", docs["registration"]) for x in docs["plan"]["reads"]]
    calls = []

    def acquire(request, **limits):
        index = requests.index(request)
        value = copy.deepcopy(raw[docs["plan"]["reads"][index]["name"]])
        if len(calls) == len(requests):
            value["metadata"]["resourceVersion"] = "13"
        calls.append(request)
        return value

    with pytest.raises(ValueError, match="pinned source"):
        o.observe_fixture(
            **docs,
            hashes=rebind(docs),
            primary=primary,
            backup=backup,
            transport=acquire,
            phase="before",
            earliest=1800001270,
            latest=1800001280,
            clock=lambda: 1800001270,
            monotonic=lambda: 0
        )
    assert len(calls) == len(requests) + 1
    assert not (primary / "observer-before-observation.json").exists()


def test_guard_denies_transports_and_sensitive_files(tmp_path):
    import socket
    import subprocess
    import sys

    if not getattr(sys, "_lab_domain_synthetic_guard", False):
        pytest.skip("Deny probes run only under the installed synthetic guard")

    with pytest.raises(PermissionError, match="network/process"):
        socket.getaddrinfo("synthetic.invalid", 1)
    with pytest.raises(PermissionError, match="network/process"):
        subprocess.Popen(["synthetic-denied-process"])
    with pytest.raises(PermissionError, match="protected"):
        (tmp_path / ".env.fixture").read_bytes()


@pytest.mark.parametrize(
    "selector",
    [
        'http_count{job=~".*"}',
        'http_count{job="native-metrics"} offset 1m',
        '{job="native-metrics"}',
        'http_count{job="native-metrics"} or other{}'
    ]
)
def test_broad_or_feature_selectors_denied_before_read(tmp_path, selector):
    with pytest.raises(ValueError):
        run(
            tmp_path,
            mutation=lambda d,
            r: d["plan"]["reads"][4].update(selector=selector),
            transport=lambda *a,
            **k: pytest.fail("dispatch")
        )


def test_oversized_projection_and_response_label_mismatch(tmp_path):
    with pytest.raises(ValueError, match="Bounded"):
        o.project(
            "buildinfo",
            {
                "status": "success",
                "data": {"version": "x" * (o.MAX_BYTES + 1), "revision": "fixture"}
            },
            namespace="default"
        )
    with pytest.raises(ValueError, match="exact selector"):
        run(
            tmp_path,
            mutation=lambda d,
            r: r["http_series"]["data"][0].update(service_name="other")
        )
