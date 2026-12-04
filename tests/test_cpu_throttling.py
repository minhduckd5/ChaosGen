import copy

import pytest

from chaosgen.evaluation import cpu_throttling
from chaosgen.evaluation.k8s_scenario_target import to_batch
from chaosgen.evaluation.telemetry_evidence import build_report
from chaosgen.ingestion import live_evidence
from tests.test_http_evidence import evidence, triage
from tests.test_telemetry_evidence import write_capture

BASE_START, OBS_START = 360, 360 + 60 * 60
END = OBS_START + 5 * 60


def throttling(services, start=BASE_START, end=END, source="fixture"):
    return {"schema": cpu_throttling.SCHEMA, "source_provenance": source, "start": start, "end": end,
            "services": services}


def flat(value, start=BASE_START, end=END, overrides=None):
    overrides = overrides or {}
    return [[t, overrides.get(t, value)] for t in range(start + 60, end + 1, 60)]


@pytest.fixture
def captures(tmp_path):
    return (write_capture(tmp_path / "obs.json", OBS_START, 5),
            write_capture(tmp_path / "base.json", BASE_START, 60))


def _incident(minutes=range(OBS_START + 60, END + 1, 60), share=0.7):
    return flat(0.0, overrides={t: share for t in minutes})


def test_throttled_service_with_user_impact_is_eligible_and_ranked(captures):
    obs, base = captures
    report = build_report([obs], [base], http=evidence(OBS_START, 5, errors={OBS_START + 120: 0.5, OBS_START + 180: 0.5}),
                          http_baseline=[evidence(BASE_START, 60)],
                          throttling=throttling({"adservice": _incident(), "checkoutservice": flat(0.0)}))
    row = triage(report, "adservice")
    assert (row["verdict"], row["reason"]) == ("eligible", "deviation_with_user_impact")
    assert [d["signal"] for d in row["deviations"]] == ["cpu_throttled"]
    signal = next(s for s in report["services"] if s["service"] == "adservice")["signals"]["cpu_throttled"]
    assert signal["unit"] == "share" and signal["baseline_comparison"]["reference_high"] == cpu_throttling.FLOOR
    assert triage(report, "checkoutservice")["verdict"] == "noise"
    ranked = report["eligible_ranking"][0]
    assert ranked["service"] == "adservice" and ranked["resource_overshoot"] == pytest.approx(7.0)


def test_small_healthy_throttling_stays_below_the_floor(captures):
    # paymentservice-like: a few percent throttled now and then is normal.
    obs, base = captures
    report = build_report([obs], [base], throttling=throttling({
        "adservice": flat(0.0, overrides={t: 0.06 for t in range(OBS_START + 60, END + 1, 60)}),
        "checkoutservice": flat(0.0)}))
    assert triage(report, "adservice")["verdict"] == "noise"


def test_one_isolated_throttled_minute_is_not_a_deviation(captures):
    obs, base = captures
    report = build_report([obs], [base], throttling=throttling({"adservice": _incident([OBS_START + 120], 0.4),
                                                               "checkoutservice": flat(0.0)}))
    row = triage(report, "adservice")
    assert row["deviations"] == [] and [e["signal"] for e in row["isolated_excursions"]] == ["cpu_throttled"]


def test_a_service_without_a_cpu_limit_gets_no_throttling_signal(captures):
    obs, base = captures
    report = build_report([obs], [base], throttling=throttling({"adservice": [], "checkoutservice": flat(0.0)}))
    adservice = next(s for s in report["services"] if s["service"] == "adservice")
    assert "cpu_throttled" not in adservice["signals"]
    assert triage(report, "adservice")["verdict"] == "noise"


def test_report_without_throttling_is_unchanged(captures):
    obs, base = captures
    report = build_report([obs], [base])
    assert all("cpu_throttled" not in s["signals"] for s in report["services"])


def test_throttling_must_share_source_and_cover_the_windows(captures):
    obs, base = captures
    services = {"adservice": flat(0.0)}
    with pytest.raises(ValueError):
        build_report([obs], [base], throttling=throttling(services, source="other"))
    with pytest.raises(ValueError):
        build_report([obs], [base], throttling=throttling({"adservice": flat(0.0, start=OBS_START)}, start=OBS_START))


@pytest.mark.parametrize("mutate", [
    lambda d: d.update(schema="other"),
    lambda d: d.update(start=61),
    lambda d: d["services"]["adservice"].append([END + 60, 0.1]),
    lambda d: d["services"]["adservice"].__setitem__(0, [BASE_START + 60, 1.5]),
    lambda d: d["services"]["adservice"].__setitem__(1, [BASE_START + 60, 0.0]),
    lambda d: d.update(extra=1),
])
def test_loader_rejects_malformed_throttling(mutate):
    document = copy.deepcopy(throttling({"adservice": flat(0.0)}))
    mutate(document)
    with pytest.raises(ValueError):
        cpu_throttling.load(document)


class FakeProm:
    def __init__(self, result):
        self.result, self.queries = result, []

    def get(self, path, params):
        assert path == "/api/v1/query_range"
        self.queries.append(params)
        return {"status": "success", "data": {"resultType": "matrix", "result": self.result}}


def test_collector_takes_the_highest_pod_per_minute_and_clamps():
    prom = FakeProm([
        {"metric": {"pod": "productcatalogservice-85869cff46-tq9xz"}, "values": [[600, "0"], [660, "0.2"]]},
        {"metric": {"pod": "productcatalogservice-7fc7b8dbb4-qvmc5"}, "values": [[660, "0.7"], [720, "1.0000001"],
                                                                                [750, "0.9"], [780, "NaN"]]}])
    doc = live_evidence.collect_throttling(prom, 540, 780, roster=("productcatalogservice", "adservice"))
    loaded = cpu_throttling.load(doc)
    assert loaded["services"] == {"productcatalogservice": [[600, 0.0], [660, 0.7], [720, 1.0]], "adservice": []}
    query = prom.queries[0]
    assert (query["start"], query["end"], query["step"]) == (600, 780, 60)
    assert "container_cpu_cfs_throttled_periods_total" in query["query"] and "container_cpu_cfs_periods_total" in query["query"]


def test_collector_refuses_a_pod_outside_the_roster():
    prom = FakeProm([{"metric": {"pod": "intruder-1-2"}, "values": [[600, "0.5"]]}])
    with pytest.raises(ValueError):
        live_evidence.collect_throttling(prom, 540, 780, roster=("adservice",))


def test_long_generated_names_never_end_on_a_dash():
    batch = to_batch({"name": "productcatalogservice-restart-impact",
                      "stages": [{"steps": [{"unit": "productcatalogservice", "fault": "kill", "dose": 0, "seconds": 30}]}]},
                     "default")
    assert batch["name"] == "productcatalogservice-restart"
    assert batch["stages"][0]["steps"][0]["name"] == "productcatalogservice-restart-s1"
