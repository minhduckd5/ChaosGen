import json

from chaosgen.evaluation.corpus_audit import classify_audit_file, stratified_audit_files


def test_semantic_classifier_separates_non_telemetry_from_metrics(tmp_path):
    fault = tmp_path / "fault_labels.csv"
    fault.write_text("timestamp,fault,label\n1,cpu,1\n", encoding="utf-8")
    graph = tmp_path / "graph.csv"
    graph.write_text(",svc-a,svc-b\nsvc-a,0,1\n", encoding="utf-8")
    log = tmp_path / "service_log.csv"
    log.write_text("Timestamp,TraceID,SpanID,Log\n1,t,s,failed\n", encoding="utf-8")
    metric = tmp_path / "service_metrics.csv"
    metric.write_text("timestamp,latency,error_rate\n1700000000,0.2,0\n", encoding="utf-8")
    password = tmp_path / "passwd.txt"
    password.write_text("secret", encoding="utf-8")

    assert classify_audit_file(fault).kind == "labels"
    assert classify_audit_file(graph).kind == "topology"
    assert classify_audit_file(log).kind == "logs"
    assert classify_audit_file(metric).kind == "telemetry"
    password_class = classify_audit_file(password)
    assert password_class.kind == "metadata"
    assert password_class.sensitive


def test_prometheus_json_requires_complete_bounded_document(tmp_path):
    path = tmp_path / "prometheus-response.json"
    payload = {
        "status": "success",
        "data": {
            "resultType": "matrix",
            "result": [{
                "metric": {"service": "checkout"},
                "values": [[index, str(index / 10)] for index in range(7000)],
            }],
        },
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert path.stat().st_size > 65536
    classification = classify_audit_file(path)
    assert classification.kind == "telemetry"
    assert classification.reason == "prometheus schema"


def test_metric_with_loader_incompatible_primary_time_requires_adapter(tmp_path):
    path = tmp_path / "pod_metric.csv"
    path.write_text(
        "Time,TimeStamp,CpuUsage\n"
        "2022-08-22 03:51:19.607158889 +0000 UTC m=+0.11,1661140279,1.7\n",
        encoding="utf-8",
    )
    classification = classify_audit_file(path)
    assert classification.kind == "telemetry"
    assert classification.requires_adapter


def test_stratified_scan_keeps_metric_when_metadata_sorts_first(tmp_path):
    (tmp_path / "alerts.json").write_text("{}", encoding="utf-8")
    (tmp_path / "graph.csv").write_text(",a,b\na,0,1\n", encoding="utf-8")
    nested = tmp_path / "z-nested"
    nested.mkdir()
    (nested / "metrics.csv").write_text("timestamp,cpu\n1700000000,0.5\n", encoding="utf-8")

    selected, scan = stratified_audit_files(tmp_path, limit=3)
    kinds = {classification.kind for _, classification in selected}
    assert "telemetry" in kinds
    assert "metadata" in kinds
    assert "topology" in kinds
    assert scan["selection"] == "breadth-first semantic kind/signal-family/scope strata"
