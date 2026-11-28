"""Audited experiments leave the baseline, and a baseline can be pinned to a fixed past window."""
import time

import pytest

from chaosgen.evaluation import http_evidence
from chaosgen.evaluation.telemetry_evidence import build_report
from chaosgen.ingestion import host_evidence, system_profiles
from chaosgen.storage.audit import UNCLOSED_RUN_SECONDS, AuditStore, TargetClusterContext, experiment_windows
from tests.test_host_evidence import PROFILE, START, FakePrometheus, plan12_host
from tests.test_http_evidence import evidence, triage
from tests.test_live_evidence_route import HEADERS, URL, _payload, client  # noqa: F401 (fixture)
from tests.test_telemetry_evidence import write_capture

from chaosgen.api.routes import telemetry


def _emit(store, event_type, run_id=None, infra_id=None):
    context = TargetClusterContext(environment_hint="kubernetes", infra_id=infra_id) if infra_id else None
    store.emit(event_type=event_type, path_used="api_hitl", actor="synthetic", run_id=run_id,
               target_cluster_context=context)


def test_audit_runs_become_fault_spans(tmp_path, monkeypatch):
    store = AuditStore(tmp_path / "audit.jsonl")
    clock = iter(range(1_000_000, 1_000_000 + 100 * 60, 60))
    monkeypatch.setattr("chaosgen.storage.audit.datetime", _FixedClock(clock))
    _emit(store, "inject_started", "a", "connect-kubernetes:boutique")   # 1_000_000
    _emit(store, "inject_finished", "a")                                 # +60
    _emit(store, "rollback", "a")                                        # +120: the last stop wins
    _emit(store, "inject_started")                                       # no run id: a discovery call, not a fault
    _emit(store, "inject_finished")
    _emit(store, "inject_started", "b")                                  # +300, never stopped
    _emit(store, "approved", "c")                                        # approved but never injected
    runs = experiment_windows(store.iter_events())
    assert [r["run_id"] for r in runs] == ["a", "b"]
    assert runs[0] == {"run_id": "a", "start": 1_000_000, "end": 1_000_120, "closed": True,
                       "infra_id": "connect-kubernetes:boutique"}
    assert runs[1]["closed"] is False and runs[1]["end"] == runs[1]["start"] + UNCLOSED_RUN_SECONDS


class _FixedClock:
    """datetime stand-in whose now() walks a fixed sequence; fromisoformat stays real."""
    def __init__(self, ticks):
        from datetime import datetime, timezone
        self._ticks, self._dt, self._tz = ticks, datetime, timezone

    def now(self, tz=None):
        return self._dt.fromtimestamp(next(self._ticks), self._tz.utc)

    def fromisoformat(self, value):
        return self._dt.fromisoformat(value)


def test_experiment_minutes_cover_the_fault_and_its_recovery_inside_the_span():
    run = {"run_id": "r", "start": 100, "end": 130, "closed": True}
    assert http_evidence.experiment_minutes([run], 0, 10_000) == set(range(120, 481, 60))
    assert http_evidence.experiment_minutes([run], 300, 420) == {360, 420}
    minutes, runs = http_evidence.screen_experiments([run, {**run, "run_id": "later", "start": 9000, "end": 9030}],
                                                     [(0, 600)])
    assert runs == [run] and minutes == set(range(120, 481, 60))


def test_a_fault_without_errors_in_the_baseline_no_longer_hides_a_repeat(tmp_path):
    # A ladder's earlier CPU step ran hot in the baseline but served no 5xx, so the error screen kept it.
    base_start, obs_start = 360, 360 + 120 * 60
    hot = list(range(base_start + 60, base_start + 40 * 60 + 1, 60))
    obs = write_capture(tmp_path / "obs.json", obs_start, 5, peak_ticks=[obs_start + 120, obs_start + 180])
    base = write_capture(tmp_path / "base.json", base_start, 120, peak_ticks=hot)
    args = dict(http=evidence(obs_start, 5), http_baseline=[evidence(base_start, 120)])
    assert triage(build_report([obs], [base], **args), "adservice")["verdict"] == "noise"
    step = {"run_id": "step-1", "start": base_start, "end": base_start + 35 * 60, "closed": True}
    report = build_report([obs], [base], **args, experiments=[step])
    assert triage(report, "adservice")["verdict"] == "transient"
    assert report["baseline_experiments"] == {"minutes": 40, "runs": [step]}
    assert report["user_impact"]["baseline_screen"]["experiment_runs"] == [step]
    assert report["user_impact"]["baseline_screen"]["excluded_minutes"] == 0   # the 5xx screen found nothing


def test_latency_from_an_earlier_fault_no_longer_raises_the_impact_limit():
    base_start, obs_start = 360, 360 + 120 * 60
    baseline = evidence(base_start, 120)
    slow = range(base_start + 60, base_start + 20 * 60 + 1, 60)
    baseline["services"]["frontend"]["latency_p95"] = [[t, 0.5 if t in slow else 0.05]
                                                       for t, _ in baseline["services"]["frontend"]["latency_p95"]]
    observation = evidence(obs_start, 5)
    observation["services"]["frontend"]["latency_p95"] = [[t, 0.4 if i in (1, 2) else 0.05]
                                                          for i, (t, _) in enumerate(observation["services"]["frontend"]["latency_p95"])]
    docs = http_evidence.load(observation), [http_evidence.load(baseline)]
    assert http_evidence.evaluate(*docs)["windows"] == []
    step = {"run_id": "step-1", "start": base_start, "end": base_start + 15 * 60, "closed": True}
    result = http_evidence.evaluate(*docs, experiments=[step])
    assert [(w["signal"], w["minutes"]) for w in result["windows"]] == [("latency_p95", 2)]
    assert result["baseline_screen"]["experiment_minutes"] == 20


def test_a_baseline_mostly_spent_on_experiments_is_not_evaluated():
    base_start, obs_start = 360, 360 + 60 * 60
    docs = http_evidence.load(evidence(obs_start, 5)), [http_evidence.load(evidence(base_start, 60))]
    step = {"run_id": "step-1", "start": base_start, "end": base_start + 15 * 60, "closed": True}
    assert http_evidence.evaluate(*docs, experiments=[step])["status"] == "no_baseline"


def test_an_experiment_outside_the_baseline_changes_nothing(tmp_path):
    obs = write_capture(tmp_path / "obs.json", 3960, 5, peak_ticks=[4080, 4140])
    base = write_capture(tmp_path / "base.json", 360, 60)
    far = {"run_id": "old", "start": 100_000, "end": 100_030, "closed": True}
    report = build_report([obs], [base], http=evidence(3960, 5), http_baseline=[evidence(360, 60)], experiments=[far])
    assert report["baseline_experiments"] == {"minutes": 0, "runs": []}


def _host(**kwargs):
    profile, digest = system_profiles.from_host_profile(plan12_host())
    prom = FakePrometheus()
    return (*host_evidence.collect(profile, digest, 30, 2, START, 120, prom=prom, **kwargs), prom)


def test_host_fixed_baseline_is_queried_and_labeled():
    pinned = START - 3600
    _, window, prom = _host(baseline_end=pinned)
    assert (window["baseline_start"], window["baseline_end"], window["baseline_kind"]) == (pinned - 7200, pinned, "fixed")
    assert _host()[1]["baseline_kind"] == "lookback"
    with pytest.raises(ValueError, match="no later than the window start"):
        _host(baseline_end=START + 60)
    with pytest.raises(ValueError, match="whole minute"):
        _host(baseline_end=pinned + 7)


def test_host_report_lists_the_experiments_it_left_out():
    step = {"run_id": "step-1", "start": START - 1800, "end": START - 1500, "closed": True}
    report, _, _ = _host(experiments=[step])
    # 5 fault minutes and 5 recovery minutes
    assert report["baseline_experiments"]["runs"] == [step] and report["baseline_experiments"]["minutes"] == 10


def test_route_passes_a_fixed_baseline_through(client, monkeypatch, tmp_path):  # noqa: F811
    seen = []
    def collect(minutes, hours, start=None, baseline_end=None):
        seen.append((start, baseline_end))
        return _payload(tmp_path)
    monkeypatch.setattr(telemetry, "_collect_live_payload", collect)
    pinned = (int(time.time()) - 86400) // 60 * 60
    assert client.post(URL + f"?baseline_end={pinned}", headers=HEADERS).status_code == 200
    assert seen == [(None, pinned)]


def test_route_validates_a_fixed_baseline_before_collecting(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(telemetry, "_collect_live_payload", lambda *_, **__: pytest.fail("must not collect"))
    now = int(time.time())
    assert client.post(URL + f"?baseline_end={(now - 3600) // 60 * 60 + 7}", headers=HEADERS).status_code == 422
    assert client.post(URL + f"?baseline_end={(now - 20 * 86400) // 60 * 60}", headers=HEADERS).status_code == 422


def test_uploaded_experiments_are_validated(tmp_path):
    payload, _ = _payload(tmp_path)
    with pytest.raises(ValueError):
        telemetry.EvidenceCaptureUpload.model_validate({**payload, "experiments": [{"run_id": "x", "start": 10, "end": 5}]})
    upload = telemetry.EvidenceCaptureUpload.model_validate(
        {**payload, "experiments": [{"run_id": "x", "start": 360, "end": 600}]})
    assert upload.experiments[0].closed is True


def test_system_profiles_only_screen_runs_aimed_at_them(tmp_path, monkeypatch):
    monkeypatch.setenv("CHAOSGEN_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    store = AuditStore()
    _emit(store, "inject_started", "lab", "connect-kubernetes:boutiq01aaaa")
    _emit(store, "inject_started", "school", f"connect-kubernetes:{PROFILE}")
    _emit(store, "inject_started", "legacy")
    assert [r["run_id"] for r in telemetry._audited_experiments(PROFILE)] == ["school"]
    assert {r["run_id"] for r in telemetry._audited_experiments()} == {"lab", "school", "legacy"}


def _audit_file(path, run_id, start, stop):
    import json as _json
    from datetime import datetime, timezone
    from chaosgen.storage.audit import AuditEvent

    rows = [AuditEvent(actor="synthetic", event_type=kind, path_used="api_hitl", run_id=run_id,
                       timestamp=datetime.fromtimestamp(at, timezone.utc).isoformat()).model_dump(mode="json")
            for kind, at in (("inject_started", start), ("inject_finished", stop))]
    path.write_text("".join(_json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    return path


def _cli(tmp_path, capsys, monkeypatch, *flags):
    import json as _json
    from chaosgen.evaluation import telemetry_evidence

    base_start, obs_start = 360, 360 + 120 * 60
    hot = list(range(base_start + 60, base_start + 40 * 60 + 1, 60))
    obs = write_capture(tmp_path / "obs.json", obs_start, 5, peak_ticks=[obs_start + 120, obs_start + 180])
    base = write_capture(tmp_path / "base.json", base_start, 120, peak_ticks=hot)
    (tmp_path / "http.json").write_text(_json.dumps(evidence(obs_start, 5)))
    (tmp_path / "http-base.json").write_text(_json.dumps(evidence(base_start, 120)))
    monkeypatch.setenv("CHAOSGEN_AUDIT_LOG", str(_audit_file(tmp_path / "default.jsonl", "step-1", base_start,
                                                             base_start + 35 * 60)))
    telemetry_evidence.main(["--capture", str(obs), "--baseline", str(base), "--http", str(tmp_path / "http.json"),
                             "--http-baseline", str(tmp_path / "http-base.json"), *flags])
    report = _json.loads(capsys.readouterr().out)
    return triage(report, "adservice")["verdict"], [r["run_id"] for r in report["baseline_experiments"]["runs"]]


def test_cli_drops_runs_from_the_machine_audit_log_by_default(tmp_path, capsys, monkeypatch):
    assert _cli(tmp_path, capsys, monkeypatch) == ("transient", ["step-1"])


def test_cli_reads_an_explicit_audit_log_or_none(tmp_path, capsys, monkeypatch):
    other = _audit_file(tmp_path / "other.jsonl", "elsewhere", 360, 360 + 35 * 60)
    assert _cli(tmp_path, capsys, monkeypatch, "--audit-log", str(other)) == ("transient", ["elsewhere"])
    assert _cli(tmp_path, capsys, monkeypatch, "--no-audit-log") == ("noise", [])


def test_cli_refuses_a_missing_audit_log_or_both_flags(tmp_path, capsys, monkeypatch):
    with pytest.raises(SystemExit):
        _cli(tmp_path, capsys, monkeypatch, "--audit-log", str(tmp_path / "missing.jsonl"))
    with pytest.raises(SystemExit):
        _cli(tmp_path, capsys, monkeypatch, "--audit-log", str(tmp_path / "default.jsonl"), "--no-audit-log")
