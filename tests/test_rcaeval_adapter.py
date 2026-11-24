"""RCAEval source adapter checks before public corpus certification."""

import csv
import json

from chaosgen.evaluation.rcaeval_adapter import load_rcaeval_entity_dataset
from chaosgen.telemetry.log_signal_contract import count_log_rates


def _source_files(tmp_path, *, extra_unmapped=False):
    metrics = tmp_path / "metrics.json"
    logs = tmp_path / "logs.csv"
    metrics.write_text(json.dumps({
        "checkoutservice_cpu": [[100, 0.1], [160, 0.2], [220, 0.3]],
        "checkoutservice_error": [[100, 0], [160, 1], [220, 0]],
        "metadata_note": "not telemetry",
    }), encoding="utf-8")
    with logs.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=["timestamp", "container_name", "message"])
        writer.writeheader()
        writer.writerows([
            {"timestamp": 100, "container_name": "checkoutservice", "message": "ready"},
            {"timestamp": 130, "container_name": "checkoutservice", "message": "ERROR timeout"},
            {"timestamp": 160, "container_name": "checkoutservice", "message": "CRITICAL failure"},
        ])
        if extra_unmapped:
            writer.writerow({"timestamp": 170, "container_name": "other", "message": "ERROR"})
    return metrics, logs


def test_rcaeval_adapter_counts_trailing_log_window_and_keeps_missing(tmp_path):
    dataset, report = load_rcaeval_entity_dataset(*_source_files(tmp_path))
    series = {item.metric_name: item for item in dataset.metrics}

    assert report["alignment"]["match_ratio"] == 1
    assert report["log_signal_status"] == "provisional_alignment_passed"
    assert report["certification_status"] == "pending_manual_review"
    assert report["training_started"] is False
    assert report["metric_unit_status"] == "unverified"
    assert [sample.timestamp for sample in series["rcaeval__log_volume"].samples] == [100, 160]
    assert [sample.value for sample in series["rcaeval__log_volume"].samples] == [1 / 60, 2 / 60]
    assert [sample.value for sample in series["rcaeval__log_error_rate"].samples] == [0, 2 / 60]
    assert count_log_rates(
        [(100, "ready"), (130, "ERROR timeout"), (160, "CRITICAL failure")],
        evaluation_time=160, coverage_verified=True,
    ) == (series["rcaeval__log_volume"].samples[1].value,
          series["rcaeval__log_error_rate"].samples[1].value)
    assert dataset.logs == []
    assert "ERROR timeout" not in json.dumps(report)


def test_rcaeval_adapter_blocks_log_signals_when_entity_alignment_fails(tmp_path):
    dataset, report = load_rcaeval_entity_dataset(*_source_files(tmp_path, extra_unmapped=True))

    assert report["alignment"]["match_ratio"] == 0.75
    assert report["log_signal_status"] == "blocked_alignment"
    assert report["log_signal_series"] == 0
    assert all("log_" not in item.metric_name for item in dataset.metrics)
