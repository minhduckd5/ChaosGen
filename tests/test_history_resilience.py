"""History shows the users axis beside the checks, from cached run-window evidence only; it never runs Analyze."""
import json

from chaosgen.advisor import report_store
from chaosgen.api.routes import experiments, telemetry

from tests.test_host_fault_verdict import receipt

HOST_RUN = "0123456789abcdef"


def _host(tmp_path, monkeypatch):
    from chaosgen.config import paths
    from chaosgen.storage import host_fault_queue

    folder = tmp_path / "host_fault_receipts"
    folder.mkdir()
    (folder / f"host-fault-{HOST_RUN}.json").write_text(json.dumps(receipt()), encoding="utf-8")
    monkeypatch.setattr(paths, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(host_fault_queue, "load", lambda path=None: [])
    return folder


def _rated(run_id, infra_id):
    run = {"run_id": run_id, "infra_id": infra_id, "status": "COMPLETED", "outcome": "NOT_JUDGED"}
    [row] = experiments._rate_kubernetes_runs(experiments._judge_host_runs([run]))
    return row


def test_a_bare_metal_run_whose_window_was_not_read_is_not_judged_yet(tmp_path, monkeypatch):
    _host(tmp_path, monkeypatch)
    row = _rated(HOST_RUN, "connect-host:p12")
    assert row["outcome"] == "PASS"   # the checks axis comes from the receipt
    assert row["resilience"]["class"] == "not_judged" and "Open the run's verdict" in row["resilience"]["reason"]


def test_a_bare_metal_run_takes_its_class_from_the_cached_window(tmp_path, monkeypatch):
    folder = _host(tmp_path, monkeypatch)
    window = {"observation_start": 0, "observation_minutes": 10, "baseline_end": 0}
    cached = folder / f"host-fault-run-window-{HOST_RUN}.json"
    cached.write_text(json.dumps({"status": "none", "window": window, "detail": "no user impact"}), encoding="utf-8")
    assert _rated(HOST_RUN, "connect-host:p12")["resilience"]["class"] == "resilient"

    impact = {"service": "web", "signal": "error_rate", "first_minute_end": 120, "last_minute_end": 600, "peak": 0.2}
    cached.write_text(json.dumps({"status": "observed", "window": window, "impact_windows": [impact], "faults": [],
                                  "detail": "errors rose"}), encoding="utf-8")
    row = _rated(HOST_RUN, "connect-host:p12")
    assert row["outcome"] == "PASS" and row["resilience"]["class"] == "collapsed"   # passed, but users were still hurt


def _k8s(run_id, **meta):
    path = report_store.run_verdict_path(run_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"claim": "cart stays ready", "verdict": "pass", "rationale": "held", "checks": [], "experiment_name": "cart-kill",
                                "metadata": {"run_id": run_id, **meta}}), encoding="utf-8")


def test_kubernetes_runs_are_rated_without_reading_their_window(monkeypatch):
    monkeypatch.setattr(telemetry, "_audited_experiments", lambda profile_id=None: [])
    ids = [f"0000000{n}-0000-0000-0000-000000000000" for n in range(5)]
    _k8s(ids[0], run_outcome="PASS", recovery_status="fail")
    _k8s(ids[1], run_outcome="ERROR")
    _k8s(ids[2], run_outcome="PASS", recovery_status="pass")
    _k8s(ids[3], run_outcome="PASS", resilience="recovered", resilience_reason="came back in 2 minutes")
    classes = [_rated(run_id, "connect-kubernetes:lab").get("resilience", {}).get("class") for run_id in ids]
    # a failed recovery, no answer, no window cached yet, a class already on the verdict, no verdict saved at all
    assert classes == ["collapsed", "untested", "not_judged", "recovered", None]
