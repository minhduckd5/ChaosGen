import json

import pytest

from chaosgen.evaluation.telemetry_evidence import build_report, inspect_detail
from chaosgen.ml.frozen_capture import METRICS, SCHEMA


def write_capture(path, start, minutes, *, peak_ticks=(), missing_ticks=(), source="fixture",
                  services=("adservice", "checkoutservice")):
    groups = {role: [] for role in ("resources", "resources_clock", "network", "network_clock")}
    bindings = {}
    for service in services:
        bindings[service] = {"namespace": "default", "pod": service, "uid": service,
                             "node": "test-node", "pod_cgroup_id": "/" + service}
        metric = "container_memory_working_set_bytes"
        assert metric in METRICS
        labels = {"source_metric": metric, "namespace": "default", "pod": service,
                  "node": "test-node", "id": "/" + service}
        ticks = [tick for tick in range(start - 360, start + (minutes + 1) * 60, 60)
                 if service != "adservice" or tick not in missing_ticks]
        values = [[tick, 140 if service == "adservice" and tick in peak_ticks else 110] for tick in ticks]
        groups["resources"].append({"metric": labels, "values": values})
        groups["resources_clock"].append({"metric": labels, "values": [[tick, tick] for tick in ticks]})
    capture = {"schema": SCHEMA, "source_provenance": source, "bindings": bindings,
               "support_start": start - 360, "analysis_start": start,
               "analysis_end": start + minutes * 60,
               "items": [{"role": role, "response": {"status": "success", "data": {
                   "resultType": "matrix", "result": rows}}} for role, rows in groups.items()]}
    path.write_text(json.dumps(capture), encoding="utf-8")
    return path


def test_summary_stitches_contiguous_captures_and_keeps_gap_and_quiet_service(tmp_path):
    earlier = write_capture(tmp_path / "earlier.json", 360, 60)
    first = write_capture(tmp_path / "first.json", 3960, 3, peak_ticks=[4080, 4140])
    second = write_capture(tmp_path / "second.json", 4140, 4,
                           peak_ticks=[4200, 4320, 4380], missing_ticks=[4260])

    report = build_report([second, first], [earlier])
    assert report == build_report([first, second], [earlier])
    assert len(report["observation_capture_sha256"]) == 2
    assert [x["service"] for x in report["services"]] == ["adservice", "checkoutservice"]
    ad = report["services"][0]["signals"]["memory_working_set"]
    assert ad["expected_minutes"] == 7 and ad["usable_minutes"] == 5
    assert ad["gaps"] == [{"state": "unusable", "first_minute_end": 4260,
                            "last_minute_end": 4320, "minutes": 2}]
    assert ad["peak"] == {"value": 140.0, "minute_end": 4080}
    comparison = ad["baseline_comparison"]
    assert comparison["constant_reference_range"] is True
    assert comparison["peak_minus_p95"] == 30
    assert comparison["outside_episode_count"] == 2
    assert comparison["longest_outside_episode"]["minutes"] == 3
    checkout = report["services"][1]["signals"]["memory_working_set"]
    assert checkout["baseline_comparison"]["outside_minutes"] == 0
    assert report["services"][0]["signals"]["rx_bytes"]["usable_minutes"] == 0
    assert ad["series"] == {"bucket_minutes": 1, "aggregation": "max", "points": [
        [4020, 110.0], [4080, 140.0], [4140, 140.0], [4200, 140.0], [4260, None], [4320, None], [4380, 140.0]]}
    json.dumps(report, allow_nan=False)


def test_week_retains_minute_peak_and_counts_boundary_once(tmp_path):
    services = ("adservice", "cartservice", "checkoutservice", "currencyservice", "emailservice",
                "frontend", "loadgenerator", "paymentservice", "productcatalogservice",
                "recommendationservice", "redis-cart", "shippingservice")
    paths = [write_capture(tmp_path / f"day{day}.json", 86400 * day, 1440,
                           peak_ticks=[86400 * day + 60], services=services) for day in range(1, 8)]
    report = build_report(paths)
    assert tuple(service["service"] for service in report["services"]) == services
    ad = report["services"][0]["signals"]["memory_working_set"]
    assert ad["usable_minutes"] == 10080
    assert len(ad["daily"]) == 7
    assert ad["daily"][-1]["peak"]["minute_end"] == 86400 * 7 + 60
    series = ad["series"]
    assert series["bucket_minutes"] == 42 and len(series["points"]) == 240
    assert series["points"][-1][0] == 86400 * 8
    assert max(value for _, value in series["points"]) == ad["peak"]["value"]
    assert ad["baseline_comparison"]["status"] == "insufficient_baseline"


def test_triage_distinguishes_no_deviation_from_incomplete_evidence(tmp_path):
    baseline = write_capture(tmp_path / "earlier.json", 360, 60)
    complete = write_capture(tmp_path / "complete.json", 3960, 5)
    partial = write_capture(tmp_path / "partial.json", 3960, 5, missing_ticks=[4020])

    quiet, _ = build_report([complete], [baseline])["services"]
    incomplete, _ = build_report([partial], [baseline])["services"]
    unreferenced, _ = build_report([complete])["services"]
    assert quiet["triage"]["verdict"] == "noise"
    assert incomplete["triage"]["verdict"] == unreferenced["triage"]["verdict"] == "unknown"
    assert all(not row["triage"]["experiment_eligible"] for row in (quiet, incomplete, unreferenced))


def test_baseline_refuses_overlap_or_different_source(tmp_path):
    observed = write_capture(tmp_path / "observed.json", 3960, 5)
    unrelated = write_capture(tmp_path / "unrelated.json", 360, 60, source="other")
    for baseline in (observed, unrelated):
        with pytest.raises(ValueError, match="Baseline must come from the same source"):
            build_report([observed], [baseline])


def test_detail_resolves_summary_series_and_preserves_missing_minutes(tmp_path):
    first = write_capture(tmp_path / "first.json", 3960, 3, peak_ticks=[4140])
    second = write_capture(tmp_path / "second.json", 4200, 2, peak_ticks=[4260])
    report = build_report([first, second])
    signal = "memory_working_set"
    series_id = report["services"][0]["signals"][signal]["series_id"]
    args = {"namespace": "default", "service": "adservice", "signal": signal,
            "start": 4080, "end": 4260}

    detail = inspect_detail([second, first], **args)
    assert detail["series_id"] == series_id
    assert detail["points"] == [
        {"minute_end": 4140, "value": 140, "evidence_id": f"{series_id}:4140"},
        {"minute_end": 4200, "value": None, "evidence_id": None},
        {"minute_end": 4260, "value": 140, "evidence_id": f"{series_id}:4260"},
    ]
    assert inspect_detail([first, second], **{**args, "start": 4200})["points"] == detail["points"][2:]
    write_capture(second, 4200, 2)
    changed = inspect_detail([first, second], **args)
    assert changed["series_id"] != series_id
    assert changed["points"][-1]["value"] == 110


@pytest.mark.parametrize(("overrides", "message"), [
    ({"end": 7620}, "one to 60 minutes"),
    ({"start": 3961}, "minute-aligned"),
    ({"end": 7620, "start": 4020}, "inside the observation"),
    ({"namespace": "other"}, "Unknown namespace and service"),
    ({"signal": "logs"}, "Unsupported detail signal"),
])
def test_detail_rejects_requests_outside_contract(tmp_path, overrides, message):
    observed = write_capture(tmp_path / "observed.json", 3960, 60)
    args = {"namespace": "default", "service": "adservice", "signal": "memory_working_set",
            "start": 3960, "end": 7560}
    with pytest.raises(ValueError, match=message):
        inspect_detail([observed], **{**args, **overrides})


def _scale_peak(path, value):
    """Rewrite the planted 140-byte working-set samples to another value."""
    capture = json.loads(path.read_text(encoding="utf-8"))
    for item in capture["items"]:
        for row in item["response"]["data"]["result"]:
            if row["metric"].get("pod") == "adservice" and item["role"] == "resources":
                row["values"] = [[t, value if v == 140 else v] for t, v in row["values"]]
    path.write_text(json.dumps(capture), encoding="utf-8")
    return path


def _triage(report):
    return next(row for row in report["services"] if row["service"] == "adservice")["triage"]


def test_single_minute_material_excursion_is_noise_but_stays_visible(tmp_path):
    baseline = write_capture(tmp_path / "base.json", 360, 60)
    observed = write_capture(tmp_path / "obs.json", 3960, 5, peak_ticks=[4080])
    triage = _triage(build_report([observed], [baseline]))
    assert (triage["verdict"], triage["reason"]) == ("noise", "isolated_excursions_only")
    assert triage["deviations"] == [] and triage["isolated_excursions"][0]["longest_episode_minutes"] == 1


def test_sustained_material_excursion_is_a_deviation(tmp_path):
    baseline = write_capture(tmp_path / "base.json", 360, 60)
    observed = write_capture(tmp_path / "obs.json", 3960, 5, peak_ticks=[4080, 4140])
    triage = _triage(build_report([observed], [baseline]))
    assert (triage["verdict"], triage["reason"]) == ("transient", "deviation_needs_corroboration")
    assert triage["isolated_excursions"] == [] and triage["deviations"][0]["longest_episode_minutes"] == 2


def test_excursion_under_the_twenty_percent_floor_is_not_outside_the_range(tmp_path):
    baseline = write_capture(tmp_path / "base.json", 360, 60)
    observed = _scale_peak(write_capture(tmp_path / "obs.json", 3960, 5, peak_ticks=[4080, 4140]), 120)
    report = build_report([observed], [baseline])
    memory = next(r for r in report["services"] if r["service"] == "adservice")["signals"]["memory_working_set"]
    assert memory["baseline_comparison"]["outside_minutes"] == 0
    assert memory["baseline_comparison"]["reference_high"] == pytest.approx(132)
    assert _triage(report)["reason"] == "comparable_samples_within_range"


def test_a_decrease_is_never_a_deviation(tmp_path):
    baseline = write_capture(tmp_path / "base.json", 360, 60)
    observed = _scale_peak(write_capture(tmp_path / "obs.json", 3960, 5, peak_ticks=[4080, 4140]), 40)
    report = build_report([observed], [baseline])
    memory = next(r for r in report["services"] if r["service"] == "adservice")["signals"]["memory_working_set"]
    assert memory["minimum"]["value"] == 40
    assert memory["baseline_comparison"]["outside_minutes"] == 0
    assert memory["baseline_comparison"]["reference_low"] is None
    assert memory["baseline_comparison"]["direction"] == "increase_only"
    assert _triage(report)["reason"] == "comparable_samples_within_range"


def test_signal_deviating_on_most_services_is_reported_as_a_shared_cause(tmp_path):
    names = ("a", "b", "c", "d", "e")
    baseline = write_capture(tmp_path / "base.json", 360, 60, services=names)
    observed = write_capture(tmp_path / "obs.json", 3960, 5, services=names, peak_ticks=[4080, 4140])
    capture = json.loads(observed.read_text(encoding="utf-8"))
    for item in capture["items"]:                      # the helper plants the spike on adservice only
        for row in item["response"]["data"]["result"]:
            if item["role"] == "resources":
                row["values"] = [[t, 140 if t in (4080, 4140) else 110] for t, _ in row["values"]]
    observed.write_text(json.dumps(capture), encoding="utf-8")
    report = build_report([observed], [baseline])
    assert report["correlated_deviations"]["memory_working_set"] == {"services": sorted(names), "of": 5}
    assert all(row["triage"]["common_cause_suspected"] for row in report["services"])


def test_a_single_service_deviation_is_not_reported_as_shared(tmp_path):
    baseline = write_capture(tmp_path / "base.json", 360, 60)
    observed = write_capture(tmp_path / "obs.json", 3960, 5, peak_ticks=[4080, 4140])
    report = build_report([observed], [baseline])
    assert report["correlated_deviations"] == {}
    assert not any(row["triage"]["common_cause_suspected"] for row in report["services"])
