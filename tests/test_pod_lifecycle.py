import copy

import pytest

from chaosgen.evaluation import pod_lifecycle
from chaosgen.evaluation.telemetry_evidence import build_report
from chaosgen.ingestion import live_evidence
from tests.test_http_evidence import evidence, triage
from tests.test_telemetry_evidence import write_capture

BASE_START, OBS_START = 360, 360 + 60 * 60


def lifecycle(services, start=BASE_START, end=OBS_START + 5 * 60, source="fixture"):
    return {"schema": pod_lifecycle.SCHEMA, "source_provenance": source, "start": start, "end": end,
            "services": services}


def steady(service, first=BASE_START + 60, last=OBS_START + 5 * 60):
    return {"pods": [{"pod": service, "uid": service, "first_minute_end": first, "last_minute_end": last}],
            "restarts": []}


@pytest.fixture
def captures(tmp_path):
    return (write_capture(tmp_path / "obs.json", OBS_START, 5),
            write_capture(tmp_path / "base.json", BASE_START, 60))


def test_restart_during_impact_makes_the_restarting_service_eligible(captures):
    obs, base = captures
    restarting = steady("adservice")
    restarting["restarts"] = [{"pod": "adservice", "container": "server", "minute_end": OBS_START + 120, "count": 1}]
    report = build_report([obs], [base], http=evidence(OBS_START, 5, errors={OBS_START + 120: 0.5, OBS_START + 180: 0.5}),
                          http_baseline=[evidence(BASE_START, 60)],
                          lifecycle=lifecycle({"adservice": restarting, "checkoutservice": steady("checkoutservice")}))
    row = triage(report, "adservice")
    assert (row["verdict"], row["reason"]) == ("eligible", "deviation_with_user_impact")
    assert [d["signal"] for d in row["deviations"]] == ["pod_lifecycle"]
    assert triage(report, "checkoutservice")["verdict"] == "noise"
    life = next(s for s in report["services"] if s["service"] == "adservice")["pod_lifecycle"]
    assert (life["status"], life["event_count"], life["events"][0]["kind"]) == ("evaluated", 1, "restart")


def test_minutes_served_by_an_earlier_pod_are_a_replacement_not_a_telemetry_gap(tmp_path):
    missing = list(range(OBS_START + 60, OBS_START + 180 + 1, 60))
    obs = write_capture(tmp_path / "obs.json", OBS_START, 5, missing_ticks=missing)
    base = write_capture(tmp_path / "base.json", BASE_START, 60)
    churn = steady("adservice", first=OBS_START + 240)
    churn["pods"].insert(0, {"pod": "adservice-old", "uid": "old", "first_minute_end": BASE_START + 60,
                             "last_minute_end": OBS_START + 180})
    report = build_report([obs], [base], lifecycle=lifecycle({"adservice": churn, "checkoutservice": steady("checkoutservice")}))
    service = next(s for s in report["services"] if s["service"] == "adservice")
    gap = service["signals"]["memory_working_set"]["gaps"][0]
    assert (gap["state"], gap["minutes"]) == ("pod_replaced", 3)
    assert [(e["kind"], e["minute_end"]) for e in service["pod_lifecycle"]["events"]] == [("replacement", OBS_START + 240)]
    assert service["pod_lifecycle"]["pods_seen"] == 2
    assert triage(report, "adservice")["deviations"][0]["signal"] == "pod_lifecycle"


def test_pod_running_since_the_capture_start_is_not_a_replacement(captures):
    obs, base = captures
    report = build_report([obs], [base], lifecycle=lifecycle({"adservice": steady("adservice"),
                                                             "checkoutservice": steady("checkoutservice")}))
    service = next(s for s in report["services"] if s["service"] == "adservice")
    assert service["pod_lifecycle"]["event_count"] == service["pod_lifecycle"]["baseline_event_count"] == 0
    assert triage(report, "adservice")["verdict"] == "noise"


def test_baseline_events_are_reported_without_changing_the_verdict(captures):
    obs, base = captures
    earlier = steady("adservice")
    earlier["restarts"] = [{"pod": "adservice", "container": "server", "minute_end": BASE_START + 600, "count": 2}]
    report = build_report([obs], [base], lifecycle=lifecycle({"adservice": earlier, "checkoutservice": steady("checkoutservice")}))
    life = next(s for s in report["services"] if s["service"] == "adservice")["pod_lifecycle"]
    assert (life["event_count"], life["baseline_event_count"]) == (0, 1)
    assert triage(report, "adservice")["verdict"] == "noise"


def test_events_between_a_fixed_baseline_and_the_observation_are_not_baseline_events(tmp_path):
    # Plan12 2026-11-29: baseline fixed to end 14:30, earlier faults at 14:58 and 15:41 were listed as baseline events.
    gap_obs = OBS_START + 15 * 60
    obs = write_capture(tmp_path / "obs.json", gap_obs, 5)
    base = write_capture(tmp_path / "base.json", BASE_START, 60)
    earlier = steady("adservice", last=gap_obs + 5 * 60)
    earlier["restarts"] = [{"pod": "adservice", "container": "server", "minute_end": BASE_START + 600, "count": 1},
                           {"pod": "adservice", "container": "server", "minute_end": OBS_START + 300, "count": 1}]
    report = build_report([obs], [base], lifecycle=lifecycle(
        {"adservice": earlier, "checkoutservice": steady("checkoutservice", last=gap_obs + 5 * 60)}, end=gap_obs + 5 * 60))
    life = next(s for s in report["services"] if s["service"] == "adservice")["pod_lifecycle"]
    assert [e["minute_end"] for e in life["baseline_events"]] == [BASE_START + 600]
    assert life["event_count"] == 0


def test_baseline_without_samples_is_not_the_same_pod(tmp_path):
    obs = write_capture(tmp_path / "obs.json", OBS_START, 5)
    base = write_capture(tmp_path / "base.json", BASE_START, 60,
                         missing_ticks=list(range(BASE_START - 360, OBS_START + 61, 60)))
    report = build_report([obs], [base])
    row = triage(report, "adservice")
    assert row["baseline_pod_binding"] == "different_or_unverified"
    assert triage(report, "checkoutservice")["baseline_pod_binding"] == "same_pod"


def test_report_without_lifecycle_says_not_collected(captures):
    obs, base = captures
    report = build_report([obs], [base])
    assert {s["pod_lifecycle"]["status"] for s in report["services"]} == {"not_collected"}


def test_lifecycle_must_share_source_and_cover_the_windows(captures):
    obs, base = captures
    services = {"adservice": steady("adservice")}
    with pytest.raises(ValueError):
        build_report([obs], [base], lifecycle=lifecycle(services, source="other"))
    with pytest.raises(ValueError):
        build_report([obs], [base], lifecycle=lifecycle(services, start=OBS_START))


@pytest.mark.parametrize("mutate", [
    lambda d: d.update(schema="other"),
    lambda d: d.update(start=61),
    lambda d: d["services"]["adservice"]["pods"][0].update(first_minute_end=10**9),
    lambda d: d["services"]["adservice"]["restarts"].append({"pod": "a", "container": "c", "minute_end": OBS_START, "count": 0}),
    lambda d: d["services"]["adservice"].update(extra=[]),
])
def test_loader_rejects_malformed_lifecycle(mutate):
    document = copy.deepcopy(lifecycle({"adservice": steady("adservice")}))
    mutate(document)
    with pytest.raises(ValueError):
        pod_lifecycle.load(document)


class FakeProm:
    def __init__(self, results):
        self.results, self.queries = results, []

    def get(self, path, params):
        assert path == "/api/v1/query_range"
        self.queries.append(params["query"])
        key = "info" if "kube_pod_info" in params["query"] else "restarts"
        return {"status": "success", "data": {"resultType": "matrix", "result": self.results[key]}}


def test_collector_lists_pods_and_restart_minutes():
    prom = FakeProm({
        "info": [{"metric": {"pod": "cartservice-776d548597-g4xll", "uid": "u1"}, "values": [[600, "1"], [660, "1"]]},
                 {"metric": {"pod": "cartservice-776d548597-h9h4d", "uid": "u2"}, "values": [[720, "1"], [780, "1"]]}],
        "restarts": [{"metric": {"pod": "cartservice-776d548597-g4xll", "container": "server"},
                      "values": [[600, "0"], [660, "1"]]}]})
    doc = live_evidence.collect_lifecycle(prom, 540, 780, roster=("cartservice",))
    assert doc["schema"] == pod_lifecycle.SCHEMA
    cart = pod_lifecycle.load(doc)["services"]["cartservice"]
    assert [(p["uid"], p["first_minute_end"], p["last_minute_end"]) for p in cart["pods"]] == [("u1", 600, 660), ("u2", 720, 780)]
    assert cart["restarts"] == [{"pod": "cartservice-776d548597-g4xll", "container": "server", "minute_end": 660, "count": 1}]
    assert all(q.startswith("max by(pod,") for q in prom.queries)


def test_inventory_is_read_at_the_window_end_not_now():
    calls = []

    class Recording(live_evidence.Prometheus):
        def vector(self, expression, at=None):
            calls.append(at)
            return []

    assert live_evidence.inventory(Recording("http://prom"), at=1794733800) == {}
    assert calls and set(calls) == {1794733800}


def test_vector_sends_the_evaluation_time():
    import io, json as _json, urllib.parse

    seen = []

    class Opener:
        def open(self, url, timeout):
            seen.append(urllib.parse.parse_qs(urllib.parse.urlparse(url).query))
            return io.BytesIO(_json.dumps({"status": "success", "data": {"resultType": "vector", "result": []}}).encode())

    prom = live_evidence.Prometheus("http://prom", opener=Opener())
    prom.vector("up", 1794733800)
    prom.vector("up")
    assert seen[0]["time"] == ["1794733800"] and "time" not in seen[1]
