"""Scenario generation from Analyze anomalies: evidence-backed groups, the model decides within them, the validator
rejects anything else, and a rule-based draft stands in without a model. No model call: the provider is a fake."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from chaosgen.evaluation import host_scenario_generator as gen
from tests.test_host_scenario import two_hosts

# Shaped like the 9ab20680 window (kill backend-jvm): two latency impact windows, backend-jvm eligible on restarts,
# a slow callee path; plus an unrelated cpu deviation on frontend-host an hour later.
REPORT = {
    "user_impact": {"windows": [
        {"service": "backend-api", "signal": "latency_p95", "first_minute_end": 1000, "last_minute_end": 1300, "peak": 0.087},
        {"service": "frontend-nginx", "signal": "latency_p95", "first_minute_end": 1000, "last_minute_end": 1240, "peak": 0.0975},
        {"service": "frontend-nginx", "signal": "error_rate", "first_minute_end": 9000, "last_minute_end": 9120, "peak": 0.4}]},
    "services": [
        {"service": "backend-jvm", "triage": {"experiment_eligible": True, "deviations": [{"signal": "restarts", "outside_minutes": 1}],
                                              "corroborating_impact": [{"service": "backend-api", "signal": "latency_p95",
                                                                        "first_minute_end": 1000}]}},
        {"service": "frontend-host", "triage": {"experiment_eligible": True, "deviations": [{"signal": "host_cpu_busy", "outside_minutes": 4}],
                                                "corroborating_impact": [{"service": "frontend-nginx", "signal": "error_rate",
                                                                          "first_minute_end": 9000}]}},
        {"service": "backend-host", "triage": {"experiment_eligible": False, "deviations": [{"signal": "host_cpu_busy"}]}}],
    "network_paths": [{"caller": "frontend-nginx", "callee": "backend-api", "status": "callee_slow", "first_minute_end": 1000,
                       "last_minute_end": 1240, "units": []}],
}
KILL = "deviation:backend-jvm:restarts"
CPU = "deviation:frontend-host:host_cpu_busy"
LAT_API = "impact:backend-api:latency_p95:1000"
LAT_NGX = "impact:frontend-nginx:latency_p95:1000"
ERR = "impact:frontend-nginx:error_rate:9000"
PATH = "path:frontend-nginx:backend-api:1000"


def test_anomalies_get_stable_ids_and_only_eligible_units_count():
    ids = {a["id"] for a in gen.anomalies(REPORT)}
    assert ids == {KILL, CPU, LAT_API, LAT_NGX, ERR, PATH}  # backend-host is not eligible


def test_groups_link_only_by_shared_evidence():
    found = gen.anomalies(REPORT)
    groups = {frozenset(g["anomalies"]): g["evidence"] for g in gen.groups(REPORT, found)}
    assert frozenset({KILL, LAT_API, LAT_NGX, PATH}) in groups
    assert frozenset({CPU, ERR}) in groups
    first = groups[frozenset({KILL, LAT_API, LAT_NGX, PATH})]
    assert {"overlapping in time", "deviation during the user impact", "same network path"} <= set(first)


class FakeProvider:
    def __init__(self, reply):
        self.reply, self.calls = reply, []

    def complete(self, system, data, response_model):
        self.calls.append((system, data))
        return response_model.model_validate(self.reply)


def scenario(name, mode, explains, steps, group_id=None):
    return {"name": name, "mode": mode, "group_id": group_id, "explains": explains, "why": "test",
            "stages": [{"steps": s} for s in steps]}


def test_the_model_decides_within_groups_and_the_validator_rejects_the_rest():
    reply = {"scenarios": [
        scenario("crash-with-slow-path", "combined", [KILL, LAT_API, PATH],
                 [[{"unit": "frontend-host", "fault": "latency", "dose": 100, "seconds": 60}],
                  [{"unit": "backend-jvm", "fault": "kill", "dose": 0, "seconds": 30}]], "group-1"),
        scenario("cpu-spike", "per_anomaly", [CPU], [[{"unit": "frontend-host", "fault": "cpu", "dose": 10, "seconds": 60}]]),
        scenario("cross-group", "combined", [KILL, CPU], [[{"unit": "backend-jvm", "fault": "kill", "dose": 0, "seconds": 30}]]),
        scenario("invented", "per_anomaly", ["deviation:db:locks"], [[{"unit": "backend-jvm", "fault": "kill", "seconds": 30}]]),
        scenario("bad-fault", "per_anomaly", [KILL], [[{"unit": "frontend-host", "fault": "kill", "dose": 0, "seconds": 30}]]),
        scenario("two-ids", "per_anomaly", [KILL, LAT_API], [[{"unit": "backend-jvm", "fault": "kill", "seconds": 30}]]),
    ]}
    provider = FakeProvider(reply)
    out = gen.generate(REPORT, two_hosts(), provider_factory=lambda: provider)
    assert out["source"] == "model" and out["status"] == "generated"
    assert [s["name"] for s in out["scenarios"]] == ["crash-with-slow-path", "cpu-spike"]
    assert out["scenarios"][0]["group_id"] == out["groups"][0]["id"] and out["scenarios"][0]["content_id"]
    reasons = {r["scenario"]["name"]: r["reason"] for r in out["rejected"]}
    assert "without shared evidence" in reasons["cross-group"]
    assert "not observed" in reasons["invented"]
    assert "does not pass Check" in reasons["bad-fault"] and "not in frontend-host's allowed faults" in reasons["bad-fault"]
    assert "exactly one anomaly" in reasons["two-ids"]
    system, data = provider.calls[0]
    assert "candidate group" in system and '"allowed_faults"' in data and KILL in data


def test_one_per_anomaly_mode_refuses_combined_proposals():
    reply = {"scenarios": [scenario("combo", "combined", [KILL, LAT_API],
                                    [[{"unit": "backend-jvm", "fault": "kill", "seconds": 30}]], "group-1")]}
    out = gen.generate(REPORT, two_hosts(), mode="per_anomaly", provider_factory=lambda: FakeProvider(reply))
    assert out["scenarios"] == [] and "not requested" in out["rejected"][0]["reason"]


def test_without_a_model_the_rule_draft_gives_one_scenario_per_reproducible_anomaly():
    out = gen.generate(REPORT, two_hosts())
    assert out["source"] == "fallback"
    assert {(s["explains"][0], s["request"]["stages"][0]["steps"][0]["fault"]) for s in out["scenarios"]} == {(KILL, "kill"), (CPU, "cpu")}


def test_a_failing_model_falls_back_and_says_so():
    def broken():
        raise RuntimeError("no key")
    out = gen.generate(REPORT, two_hosts(), provider_factory=broken)
    assert out["source"] == "fallback" and "RuntimeError" in out["note"] and out["scenarios"]


def test_a_quiet_window_generates_nothing():
    assert gen.generate({"user_impact": {"windows": []}, "services": []}, two_hosts())["status"] == "no_anomalies"


def test_the_route_analyzes_the_window_then_generates_without_a_model_by_default(monkeypatch):
    from chaosgen.api.routes import host_faults, telemetry
    from chaosgen.config import settings as config
    from chaosgen.config.settings import ChaosGenSettings

    monkeypatch.delenv("CHAOSGEN_GATEWAY_SECRET", raising=False)
    monkeypatch.setattr(config, "load_settings", lambda: ChaosGenSettings.model_validate(
        {"connect": {"host_profiles": [two_hosts().model_dump(mode="json")]}}))
    seen = []

    async def analyze(system, minutes, hours, start, inspect, baseline_end):
        seen.append((system, minutes, hours, start, baseline_end))
        return {"report": REPORT, "live_window": {"observation_start": start}}
    monkeypatch.setattr(telemetry, "_analyze_system_live", analyze)
    monkeypatch.setattr(host_faults, "_provider_factory", lambda: pytest.fail("no model without use_model"))
    app = FastAPI()
    app.include_router(host_faults.router)
    body = TestClient(app).post("/v1/telemetry/systems/0a3597336475/generate-scenarios",
                                json={"observation_start": 600, "observation_minutes": 10, "baseline_end": 600},
                                headers={"X-Operator-Name": "synthetic-owner"}).json()
    assert seen == [("0a3597336475", 10, 2, 600, 600)]
    assert body["source"] == "fallback" and len(body["scenarios"]) == 2 and "model" not in body


def test_the_fallback_note_names_the_refusal_behind_a_retry_wrapper():
    class Refused(Exception):
        status_code = 401

    class RetryWrapper(Exception):
        pass

    def provider():
        class P:
            def complete(self, *a):
                try:
                    raise Refused("API key required")
                except Refused as inner:
                    raise RetryWrapper("retries exhausted") from inner
        return P()
    out = gen.generate(REPORT, two_hosts(), provider_factory=provider)
    assert out["note"].startswith("model unavailable (Refused HTTP 401)") and "API key" not in out["note"]
