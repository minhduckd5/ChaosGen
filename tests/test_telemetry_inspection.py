import asyncio
import json

import pytest

from chaosgen.evaluation import telemetry_inspection as inspection
from tests.test_telemetry_evidence import write_capture


class SyntheticTransport:
    def __init__(self, replies, tokens=128):
        self.replies = iter(replies)
        self.tokens = tokens
        self.requests = []

    def count_input_tokens(self, system, data):
        return self.tokens

    async def complete(self, system, data, *, max_output_tokens):
        assert max_output_tokens == inspection.MAX_OUTPUT_TOKENS
        self.requests.append(json.loads(data))
        reply = next(self.replies)
        return reply if isinstance(reply, str) else json.dumps(reply)


def assess(assessment="insufficient_evidence", citations=()):
    return {"action": "assess", "assessment": assessment, "citations": list(citations)}


def detail(start=3960, end=4260):
    return {"action": "detail", "signal": "memory_working_set", "start": start, "end": end}


def test_assessment_resolves_viewed_samples_and_retains_all_services(tmp_path):
    source = "untrusted-capture-provenance"
    observed = write_capture(tmp_path / "observation.json", 3960, 5, peak_ticks=[4200, 4260],
                             missing_ticks=[4020], source=source,
                             services=("adservice", "private-service-label"))
    baseline = write_capture(tmp_path / "baseline.json", 360, 60, source=source)
    transport = SyntheticTransport([detail(), assess("unusual", ["memory_working_set@4260"]), assess()])

    result = asyncio.run(inspection.inspect_saved_captures([observed], transport, baseline=[baseline]))

    assert result["status"] == "complete"
    assert result["usage"] == {"requests": 3, "reserved_tokens": 3 * (128 + inspection.MAX_OUTPUT_TOKENS),
                               "detail_requests": 1}
    alert, quiet = result["services"]
    assert alert["service"] == "adservice" and alert["assessment"] == "unusual"
    assert alert["first_cited_minute_end"] == alert["last_cited_minute_end"] == 4260
    assert alert["evidence"][0]["value"] == 140
    assert alert["evidence"][0]["evidence_id"].endswith(":4260")
    assert alert["impact"] == "unknown"
    assert alert["baseline_by_signal"]["memory_working_set"]["workload_match"] == "unverified"
    assert quiet["service"] == "private-service-label" and quiet["status"] == "assessed"
    assert transport.requests[0]["signals"]["memory_working_set"]["baseline"]["status"] == "historical_reference"
    assert transport.requests[1]["detail"]["points"][0] == [None, 4020, None]
    transmitted = json.dumps(transport.requests)
    for text in (source, "test-node", "adservice", "private-service-label", "observation.json"):
        assert text not in transmitted


@pytest.mark.parametrize("replies", [
    [assess("unusual", ["memory_working_set@4260"])],
    [assess("expected")],
    [assess("unusual", ["memory_working_set@4200", "memory_working_set@4200"])],
    [{**assess("unusual", ["memory_working_set@4200"]), "value": 999}],
    [detail(end=4320)],
    [detail(start=3961)],
    [{**detail(), "signal": "logs"}],
    [detail(), detail()],
    [detail(), assess("unusual", ["memory_working_set@4020"])],
    ["x" * (inspection.MAX_RESPONSE_BYTES + 1)],
])
def test_rejects_unavailable_evidence_and_out_of_scope_requests(tmp_path, replies):
    path = write_capture(tmp_path / "captured.json", 3960, 5, peak_ticks=[4200],
                         missing_ticks=[4020], services=("adservice",))
    result = asyncio.run(inspection.inspect_saved_captures([path], SyntheticTransport(replies)))
    assert result["status"] == "partial"
    assert result["services"][0]["status"] == "invalid_output"
    assert "assessment" not in result["services"][0]


@pytest.mark.parametrize(("baseline_level", "citation", "expected_status"), [
    (None, "memory_working_set@4020", "invalid_output"),     # no reference to deviate from
    (110, "memory_working_set@4020", "invalid_output"),      # cited value is inside the range
    (140, "memory_working_set@4020", "invalid_output"),      # a drop below the baseline is not a deviation
    (110, "memory_working_set@4080", "assessed"),            # cited value is a material rise above it
])
def test_unusual_requires_cited_historical_deviation(tmp_path, baseline_level, citation, expected_status):
    observed = write_capture(tmp_path / "observed.json", 3960, 5, peak_ticks=[4080, 4140],
                             services=("adservice",))
    baselines = []
    if baseline_level is not None:
        ticks = range(420, 3961, 60) if baseline_level == 140 else ()
        baselines = [write_capture(tmp_path / "baseline.json", 360, 60, peak_ticks=ticks,
                                   services=("adservice",))]
    transport = SyntheticTransport([assess("unusual", [citation])])
    result = asyncio.run(inspection.inspect_saved_captures([observed], transport, baseline=baselines))
    finding, = result["services"]
    assert finding["status"] == expected_status
    if expected_status == "assessed":
        assert finding["evidence"][0]["value"] > finding["baseline_by_signal"]["memory_working_set"]["reference_high"]
    else:
        assert finding["reason"] == "assessment_evidence"
        assert "assessment" not in finding
        rejected = finding["rejected_assessment"]
        assert rejected["assessment"] == "unusual"
        assert rejected["reason"] == "no_cited_historical_deviation"
        assert rejected["evidence"][0]["minute_end"] == 4020
        assert rejected["evidence"][0]["value"] == 110
        expected_position = "unavailable" if baseline_level is None else "inside"
        assert rejected["evidence"][0]["historical_position"] == expected_position
        # Only the 110 baseline sees the observed peak as a rise. A 140 baseline makes 110 a drop, which is ignored.
        assert bool(finding["baseline_deviations"]) == (baseline_level == 110)


@pytest.mark.parametrize(("case", "peak_ticks", "missing_ticks", "model_reply", "deviation_tick", "status"), [
    ("two_minute_spike", (4080, 4140), (), "invalid model reply", 4080, "invalid_output"),
    ("steady", (), (), assess("expected", ["memory_working_set@4020"]), None, "assessed"),
    ("missing_samples", (), tuple(range(0, 4261, 60)), assess(), None, "assessed"),
    ("planned_limit_change", tuple(range(4020, 4261, 60)), (),
     assess("expected", ["memory_working_set@4020"]), 4020, "invalid_output"),
])
def test_labeled_review_cases_preserve_deterministic_evidence(tmp_path, case, peak_ticks, missing_ticks,
                                                              model_reply, deviation_tick, status):
    baseline = write_capture(tmp_path / "baseline.json", 360, 60, services=("adservice",))
    observed = write_capture(tmp_path / "observed.json", 3960, 5, peak_ticks=peak_ticks,
                             missing_ticks=missing_ticks, services=("adservice",))
    transport = SyntheticTransport([model_reply])
    result = asyncio.run(inspection.inspect_saved_captures([observed], transport, baseline=[baseline]))
    finding, = result["services"]
    assert finding["status"] == status
    if deviation_tick is None:
        assert finding["baseline_deviations"] == []
    else:
        deviation, = finding["baseline_deviations"]
        assert deviation["value"] == 140 and deviation["baseline_p95"] == 110
        assert deviation["minute_end"] == deviation_tick
        assert deviation["evidence_id"].endswith(f":{deviation_tick}")
        assert deviation["workload_match"] == "unverified"
        if case == "planned_limit_change":
            # The labeled rollout doubled each working set to define its synthetic limit.
            assert deviation["baseline_p95"] / 220 == deviation["value"] / 280
            assert finding["rejected_assessment"]["reason"] == "observed_historical_deviation"


@pytest.mark.parametrize(("peak_ticks", "response", "reason"), [
    ((4080,), assess("expected", ["memory_working_set@4020"]), "observed_historical_deviation"),
    ((4080,), assess(), "historical_comparison_available"),
    ((), assess(), "historical_comparison_available"),
])
def test_model_cannot_discard_comparable_observations(tmp_path, peak_ticks, response, reason):
    baseline = write_capture(tmp_path / "baseline.json", 360, 60, services=("adservice",))
    observed = write_capture(tmp_path / "observed.json", 3960, 5, peak_ticks=peak_ticks, services=("adservice",))
    transport = SyntheticTransport([response])

    result = asyncio.run(inspection.inspect_saved_captures([observed], transport, baseline=[baseline]))

    finding, = result["services"]
    assert result["status"] == "partial"
    assert finding["status"] == "invalid_output" and "assessment" not in finding
    assert finding["rejected_assessment"]["reason"] == reason
    assert bool(finding["baseline_deviations"]) == bool(peak_ticks)


def test_budget_limited_service_retains_baseline_deviation(tmp_path):
    baseline = write_capture(tmp_path / "baseline.json", 360, 60, services=("adservice",))
    observed = write_capture(tmp_path / "observed.json", 3960, 5, peak_ticks=[4080, 4140],
                             services=("adservice",))
    transport = SyntheticTransport([], tokens=inspection.MAX_INPUT_TOKENS + 1)
    result = asyncio.run(inspection.inspect_saved_captures([observed], transport, baseline=[baseline]))
    finding, = result["services"]
    assert finding["status"] == "page_budget" and transport.requests == []
    assert [point["minute_end"] for point in finding["baseline_deviations"]] == [4080]


@pytest.mark.parametrize(("limit", "value", "replies", "statuses"), [
    ("MAX_REQUESTS", 1, [assess()], ["assessed", "inspection_budget"]),
    ("MAX_TOTAL_TOKENS", inspection.MAX_OUTPUT_TOKENS + 128, [assess()],
     ["assessed", "inspection_budget"]),
    ("MAX_INPUT_TOKENS", 127, [], ["page_budget", "page_budget"]),
    ("MAX_DETAIL_REQUESTS", 1, [detail(), assess(), detail()], ["assessed", "detail_budget"]),
])
def test_budget_exhaustion_records_unassessed_services(tmp_path, monkeypatch, limit, value, replies, statuses):
    monkeypatch.setattr(inspection, limit, value)
    path = write_capture(tmp_path / "captured.json", 3960, 5)
    transport = SyntheticTransport(replies)
    result = asyncio.run(inspection.inspect_saved_captures([path], transport))
    assert result["status"] == "partial"
    assert result["usage"]["requests"] == len(transport.requests) == len(replies)
    assert [service["status"] for service in result["services"]] == statuses


@pytest.mark.parametrize("batch", [
    ("adservice", "cartservice", "checkoutservice", "currencyservice", "emailservice", "frontend"),
    ("loadgenerator", "paymentservice", "productcatalogservice", "recommendationservice", "redis-cart",
     "shippingservice"),
])
def test_detail_preserves_coverage_of_labeled_six_service_batch(tmp_path, batch):
    deviations = {"adservice": (4080, 140), "cartservice": (4140, 150),
                  "paymentservice": (4200, 160), "recommendationservice": (4080, 170)}
    missing = {"frontend", "shippingservice"}
    baseline = write_capture(tmp_path / "baseline.json", 360, 60, services=batch)
    observed = write_capture(tmp_path / "observed.json", 3960, 5, services=batch)
    fixture = json.loads(observed.read_bytes())
    for item in fixture["items"]:
        for series in item["response"]["data"]["result"]:
            service = series["metric"]["pod"]
            if service in missing:
                series["values"] = [point for point in series["values"] if point[0] <= 3960]
            elif item["role"] == "resources" and service in deviations:
                tick, value = deviations[service]
                series["values"] = [[time, value if time == tick else reading]
                                    for time, reading in series["values"]]
    observed.write_text(json.dumps(fixture), encoding="utf-8")

    class DetailSeekingTransport(SyntheticTransport):
        async def complete(self, system, data, *, max_output_tokens):
            page = json.loads(data)
            self.requests.append(page)
            assert max_output_tokens == inspection.MAX_OUTPUT_TOKENS
            if '"action":"detail"' in system:
                return json.dumps(detail())
            signal = page["signals"]["memory_working_set"]
            if not signal["usable_minutes"]:
                return json.dumps(assess())
            baseline_range = signal["baseline"]
            for ref, _, value in (signal["minimum"], signal["peak"]):
                if not baseline_range["p05"] <= value <= baseline_range["p95"]:
                    return json.dumps(assess("unusual", [ref]))
            return json.dumps(assess("expected", [signal["minimum"][0]]))

    transport = DetailSeekingTransport([], tokens=inspection.MAX_INPUT_TOKENS)
    result = asyncio.run(inspection.inspect_saved_captures([observed], transport, baseline=[baseline]))
    assert result["status"] == "complete"
    assert result["usage"] == {"requests": 7, "reserved_tokens": 32256, "detail_requests": 1}
    assert [finding["service"] for finding in result["services"]] == list(batch)
    for finding in result["services"]:
        service = finding["service"]
        if service in deviations:
            assert finding["assessment"] == "unusual"
            point, = finding["evidence"]
            assert (point["minute_end"], point["value"]) == deviations[service]
        else:
            expected = "insufficient_evidence" if service in missing else "expected"
            assert finding["assessment"] == expected


def test_deadline_cancels_request_and_stops_further_calls(tmp_path, monkeypatch):
    class StalledTransport(SyntheticTransport):
        cancelled = False

        async def complete(self, system, data, *, max_output_tokens):
            try:
                await asyncio.Event().wait()
            finally:
                self.cancelled = True

    monkeypatch.setattr(inspection, "TIME_LIMIT_SECONDS", 0.1)
    path = write_capture(tmp_path / "captured.json", 3960, 4)
    transport = StalledTransport([])
    result = asyncio.run(inspection.inspect_saved_captures([path], transport))
    assert transport.cancelled
    assert result["usage"]["requests"] == 1
    assert [service["status"] for service in result["services"]] == ["inspection_timeout"] * 2


def test_detail_and_summary_use_same_validated_snapshot(tmp_path):
    path = tmp_path / "captured.json"
    write_capture(path, 3960, 5, peak_ticks=[4200], services=("adservice",))

    class ChangingTransport(SyntheticTransport):
        async def complete(self, system, data, *, max_output_tokens):
            if not self.requests:
                write_capture(path, 3960, 5, services=("adservice",))
            return await super().complete(system, data, max_output_tokens=max_output_tokens)

    baseline = write_capture(tmp_path / "baseline.json", 360, 60, services=("adservice",))
    transport = ChangingTransport([detail(), assess("unusual", ["memory_working_set@4200"])])
    result = asyncio.run(inspection.inspect_saved_captures([path], transport, baseline=[baseline]))
    assert result["services"][0]["evidence"][0]["value"] == 140
    assert ["memory_working_set@4200", 4200, 140] in transport.requests[1]["detail"]["points"]


def test_flagged_services_are_inspected_first_and_results_keep_report_order(tmp_path):
    import asyncio
    from tests.test_telemetry_evidence import write_capture
    from chaosgen.evaluation import telemetry_inspection as inspection

    # adservice carries the planted deviation. checkoutservice is steady.
    observed = write_capture(tmp_path / "o.json", 3960, 5, peak_ticks=[4080, 4140])
    baseline = write_capture(tmp_path / "b.json", 360, 60)
    windows, report = inspection.prepare_saved_captures([observed], [baseline])
    report["services"].sort(key=lambda row: row["service"], reverse=True)   # steady service first in the report
    seen = []

    class Transport:
        def count_input_tokens(self, system, data):
            return 100

        async def complete(self, system, data, *, max_output_tokens):
            seen.append(data)
            return '{"action":"assess","assessment":"insufficient_evidence","citations":[]}'

    result = asyncio.run(inspection.inspect_prepared_captures(windows, report, Transport()))
    assert [row["service"] for row in result["services"]] == ["checkoutservice", "adservice"]
    assert result["usage"]["requests"] == 2
    assert "memory_working_set" in seen[0] and '"outside_minutes":2' in seen[0]   # the flagged one went first


def _flagged_fixture(tmp_path):
    from tests.test_telemetry_evidence import write_capture
    from chaosgen.evaluation import telemetry_inspection as inspection

    observed = write_capture(tmp_path / "o.json", 3960, 5, peak_ticks=[4080, 4140])
    baseline = write_capture(tmp_path / "b.json", 360, 60)
    return inspection, *inspection.prepare_saved_captures([observed], [baseline])


def test_flagged_scope_skips_noise_services_and_sends_only_deviating_signals(tmp_path):
    import asyncio
    import json as _json

    inspection, windows, report = _flagged_fixture(tmp_path)
    sent = []

    class Transport:
        def count_input_tokens(self, system, data):
            return 100

        async def complete(self, system, data, *, max_output_tokens):
            sent.append(_json.loads(data))
            citation = next(iter(sent[-1]["signals"]["memory_working_set"]["peak"]))
            return _json.dumps({"action": "assess", "assessment": "unusual", "citations": [citation]})

    result = asyncio.run(inspection.inspect_prepared_captures(windows, report, Transport(), flagged_only=True))
    rows = {row["service"]: row for row in result["services"]}
    assert rows["checkoutservice"]["status"] == "not_inspected" and rows["checkoutservice"]["reason"] == "no_deviation"
    assert rows["adservice"]["status"] == "assessed" and rows["adservice"]["assessment"] == "unusual"
    assert result["usage"]["requests"] == 1 and len(sent) == 1
    assert set(sent[0]["signals"]) == {"memory_working_set"}          # only the deviating signal
    assert result["status"] == "complete"


def test_flagged_scope_with_nothing_flagged_makes_no_provider_call(tmp_path):
    import asyncio
    from tests.test_telemetry_evidence import write_capture
    from chaosgen.evaluation import telemetry_inspection as inspection

    observed = write_capture(tmp_path / "o.json", 3960, 5)
    baseline = write_capture(tmp_path / "b.json", 360, 60)
    windows, report = inspection.prepare_saved_captures([observed], [baseline])

    class Transport:
        def count_input_tokens(self, system, data):
            raise AssertionError("A quiet capture must not reach the provider")

        async def complete(self, *args, **kwargs):
            raise AssertionError("A quiet capture must not reach the provider")

    result = asyncio.run(inspection.inspect_prepared_captures(windows, report, Transport(), flagged_only=True))
    assert result["status"] == "complete" and result["usage"]["requests"] == 0
    assert {row["status"] for row in result["services"]} == {"not_inspected"}
