"""Invented export and CTK records generated without reading existing data."""
import copy
import json


def write_export(root, samples=4):
    (root / "prometheus").mkdir(parents=True)
    (root / "prometheus/up.json").write_text(json.dumps({
        "status": "success", "data": {"resultType": "matrix", "result": [
            {"metric": {"__name__": "up", "job": "synthetic-service"},
             "values": [[1700000000 + i * 60, str(1 + i % 3)] for i in range(samples)]}
        ]}}), encoding="utf-8")
    from datetime import datetime, timezone
    meta = {key: datetime.fromtimestamp(value, timezone.utc).isoformat()
            for key, value in (("start", 1700000000), ("end", 1700000000 + (samples - 1) * 60))}
    (root / "loki_meta.json").write_text(json.dumps(meta), encoding="utf-8")
    (root / "loki_logs.json").write_text(json.dumps({"meta": meta, "result": [
        {"stream": {"service_name": "synthetic-service"}, "values": [
            ["1700000000000000000", "synthetic ready"],
            ["1700000060000000000", "synthetic request complete"]]}
    ]}), encoding="utf-8")
    return root


def write_journals(root):
    root.mkdir()
    base = {"provenance": "generated_synthetic_only", "status": "completed", "deviated": False,
            "start": "2026-08-28T10:00:00Z", "end": "2026-08-28T10:00:30Z",
            "experiment": {"title": "multi-kill", "description": "Invented test record"},
            "run": [{"activity": {"name": name, "type": "action"}, "status": "succeeded"}
                    for name in ("terminate-cart", "terminate-shipping")], "rollbacks": []}
    for name in ("completed_no_deviation", "completed_deviated", "aborted", "activity_failure"):
        value = copy.deepcopy(base)
        if name == "completed_deviated":
            value["deviated"] = True
        elif name == "aborted":
            value["status"] = "aborted"
        elif name == "activity_failure":
            value["run"][1]["status"] = "failed"
            value["run"][1]["error"] = "Invented activity failure"
        (root / (name + ".json")).write_text(json.dumps(value), encoding="utf-8")
    return root
