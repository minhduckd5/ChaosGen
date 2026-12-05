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
        scenario("bad-fault", "per_anomaly", [CPU], [[{"unit": "frontend-host", "fault": "cpu", "dose": 10, "seconds": 999}]]),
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
    assert "does not pass Check" in reasons["bad-fault"] and "duration" in reasons["bad-fault"]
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


# The model's real 12-01 proposal for run 7798e97b: it cited the restart but held no kill, at 50 % and 30 % CPU.
REAL = scenario("group-1-combined", "combined", [LAT_API, LAT_NGX, KILL, PATH],
                [[{"unit": "backend-jvm", "fault": "cpu", "dose": 50, "seconds": 60},
                  {"unit": "frontend-host", "fault": "cpu", "dose": 30, "seconds": 60}]], "group-1")


def test_coverage_rejects_a_scenario_that_cites_a_restart_without_a_kill():
    out = gen.generate(REPORT, two_hosts(), provider_factory=lambda: FakeProvider({"scenarios": [REAL]}))
    assert out["scenarios"] == []
    assert f"{KILL} needs kill or stop on backend-jvm" in out["rejected"][0]["reason"]


def test_doses_above_the_first_rung_are_lowered_and_noted():
    fixed = {**REAL, "stages": [{"steps": [{"unit": "backend-jvm", "fault": "cpu", "dose": 50, "seconds": 60},
                                           {"unit": "frontend-host", "fault": "cpu", "dose": 30, "seconds": 60}]},
                                {"steps": [{"unit": "backend-jvm", "fault": "kill", "dose": 0, "seconds": 30}]}]}
    out = gen.generate(REPORT, two_hosts(), provider_factory=lambda: FakeProvider({"scenarios": [fixed]}))
    scenario_ = out["scenarios"][0]
    assert [st["dose"] for st in scenario_["request"]["stages"][0]["steps"]] == [10, 10]
    assert scenario_["adjustments"] == ["dose set to the first rung: stage 1: cpu on backend-jvm 50 -> 10",
                                        "dose set to the first rung: stage 1: cpu on frontend-host 30 -> 10"]


def test_a_scenario_of_effects_only_names_no_cause():
    only = scenario("effects", "combined", [LAT_API, LAT_NGX], [[{"unit": "backend-jvm", "fault": "cpu", "dose": 10, "seconds": 60}]])
    out = gen.generate(REPORT, two_hosts(), provider_factory=lambda: FakeProvider({"scenarios": [only]}))
    assert "only effects" in out["rejected"][0]["reason"]


def test_one_retry_sends_the_reasons_back_and_keeps_what_passes():
    good = {**REAL, "stages": [{"steps": [{"unit": "backend-jvm", "fault": "kill", "dose": 0, "seconds": 30}]}]}

    class Twice:
        def __init__(self):
            self.calls = []

        def complete(self, system, data, response_model):
            self.calls.append(data)
            return response_model.model_validate({"scenarios": [REAL] if len(self.calls) == 1 else [good]})
    provider = Twice()
    out = gen.generate(REPORT, two_hosts(), provider_factory=lambda: provider)
    assert len(provider.calls) == 2 and out["retried"]
    assert "your_previous_proposals_were_rejected" in provider.calls[1] and "needs kill or stop" in provider.calls[1]
    assert [s["name"] for s in out["scenarios"]] == ["group-1-combined"]
    assert [r["round"] for r in out["rejected"]] == [1]


def test_no_retry_without_rejections_or_without_a_model():
    good = scenario("kill", "per_anomaly", [KILL], [[{"unit": "backend-jvm", "fault": "kill", "dose": 0, "seconds": 30}]])
    provider = FakeProvider({"scenarios": [good]})
    assert not gen.generate(REPORT, two_hosts(), provider_factory=lambda: provider)["retried"] and len(provider.calls) == 1
    assert not gen.generate(REPORT, two_hosts())["retried"]


def test_a_deviation_on_a_protected_unit_counts_as_an_effect_not_a_cause():
    report = {**REPORT, "services": REPORT["services"] + [{"service": "backend-host", "triage": {
        "experiment_eligible": True, "deviations": [{"signal": "host_cpu_busy", "outside_minutes": 2}],
        "corroborating_impact": [{"service": "backend-api", "signal": "latency_p95", "first_minute_end": 1000}]}}]}
    hosts = two_hosts()
    hosts.telemetry.units.append(hosts.telemetry.units[0].model_copy(update={"name": "backend-host", "role": "protected",
                                                                            "allowed_faults": []}))
    held = "deviation:backend-host:host_cpu_busy"
    ok = scenario("kill-with-collateral", "combined", [KILL, held, LAT_API],
                  [[{"unit": "backend-jvm", "fault": "kill", "dose": 0, "seconds": 30}]], "group-1")
    only_effects = scenario("collateral-only", "combined", [held, LAT_API],
                            [[{"unit": "backend-jvm", "fault": "cpu", "dose": 10, "seconds": 60}]], "group-1")
    out = gen.generate(report, hosts, provider_factory=lambda: FakeProvider({"scenarios": [ok, only_effects]}))
    assert [s["name"] for s in out["scenarios"]] == ["kill-with-collateral"]
    assert "only effects" in out["rejected"][0]["reason"]
    assert next(a for a in out["anomalies"] if a["id"] == held)["reproducible"] is False


# Track A: the heap limit fell to 36 MiB; heap usage went down, heap-after-GC and the GC rate went up.
HEAP_REPORT = {
    "user_impact": {"windows": [{"service": "backend-api", "signal": "latency_p95", "first_minute_end": 1000,
                                 "last_minute_end": 2800, "peak": 0.261}]},
    "services": [{"service": "backend-jvm", "triage": {"experiment_eligible": True, "deviations": [
        {"signal": "jvm_heap_after_gc", "outside_minutes": 30}, {"signal": "jvm_gc_per_minute", "outside_minutes": 28}],
        "corroborating_impact": [{"service": "backend-api", "signal": "latency_p95", "first_minute_end": 1000}]}}],
    "network_paths": [],
}
HEAP_AFTER_GC = "deviation:backend-jvm:jvm_heap_after_gc"


def _heap_profile(allowed=("cpu", "memory", "kill", "stop", "heap")):
    profile = two_hosts()
    next(u for u in profile.telemetry.units if u.name == "backend-jvm").allowed_faults = list(allowed)
    return profile


def test_heap_pressure_is_reproduced_by_the_heap_fault_at_its_mildest_rung():
    out = gen.generate(HEAP_REPORT, _heap_profile())   # no model: the rule draft
    steps = [st for s in out["scenarios"] for stage in s["request"]["stages"] for st in stage["steps"]]
    assert {(st["unit"], st["fault"], st["dose"]) for st in steps} == {("backend-jvm", "heap", 256)}


def test_a_memory_limit_does_not_explain_heap_pressure_and_a_harsh_heap_dose_is_raised():
    memory = scenario("oom", "per_anomaly", [HEAP_AFTER_GC], [[{"unit": "backend-jvm", "fault": "memory", "dose": 64, "seconds": 60}]])
    harsh = scenario("small-heap", "per_anomaly", [HEAP_AFTER_GC], [[{"unit": "backend-jvm", "fault": "heap", "dose": 36, "seconds": 60}]])
    out = gen.generate(HEAP_REPORT, _heap_profile(), provider_factory=lambda: FakeProvider({"scenarios": [memory, harsh]}))
    assert [s["name"] for s in out["scenarios"]] == ["small-heap"]
    assert out["scenarios"][0]["request"]["stages"][0]["steps"][0]["dose"] == 256
    assert out["scenarios"][0]["adjustments"] == [
        "dose set to the first rung: stage 1: heap on backend-jvm 36 -> 256",
        "duration raised so Analyze can judge heap after GC (2 min must persist): stage 1: heap on backend-jvm 60 s -> 120 s"]
    assert any(r["scenario"]["name"] == "oom" and "needs heap on backend-jvm" in r["reason"] for r in out["rejected"])


# The 2026-12-05 run window: the heap limit the JVM reported fell from 742.4 MiB to 34.8 MiB (-Xmx 768 -> 36).
HEAP_MAX = {"jvm_heap_max": {"minimum": {"value": 36503552.0}, "baseline_comparison": {"median": 778502144.0}}}
HEAP_REPORT_WITH_LIMIT = {**HEAP_REPORT, "services": [{**HEAP_REPORT["services"][0], "signals": HEAP_MAX}]}


def test_the_heap_dose_comes_from_the_limit_seen_in_the_window_and_runs_long_enough_to_be_judged():
    profile = _heap_profile()
    profile.telemetry.max_fault_seconds = 300
    assert gen.heap_limits(HEAP_REPORT_WITH_LIMIT) == {"backend-jvm": (36, 34.8)}
    out = gen.generate(HEAP_REPORT_WITH_LIMIT, profile)   # rule draft
    step = out["scenarios"][0]["request"]["stages"][0]["steps"][0]
    assert (step["fault"], step["dose"], step["seconds"]) == ("heap", 36, gen.HEAP_MIN_SECONDS) and gen.HEAP_MIN_SECONDS == 180
    mild = scenario("mild-heap", "per_anomaly", [HEAP_AFTER_GC], [[{"unit": "backend-jvm", "fault": "heap", "dose": 512, "seconds": 60}]])
    out = gen.generate(HEAP_REPORT_WITH_LIMIT, profile, provider_factory=lambda: FakeProvider({"scenarios": [mild]}))
    step = out["scenarios"][0]["request"]["stages"][0]["steps"][0]
    assert (step["dose"], step["seconds"]) == (36, 180)   # the model's mildest dose and short run would test restarts only
    assert out["scenarios"][0]["adjustments"] == [
        "dose set from the evidence (heap limit fell to 34.8 MiB in the window): stage 1: heap on backend-jvm 512 -> 36",
        "duration raised so Analyze can judge heap after GC (2 min must persist): stage 1: heap on backend-jvm 60 s -> 180 s"]


def test_a_heap_limit_that_did_not_fall_is_no_evidence_and_the_run_never_exceeds_the_profile_limit():
    steady = {"jvm_heap_max": {"minimum": {"value": 760e6}, "baseline_comparison": {"median": 778502144.0}}}
    assert gen.heap_limits({"services": [{"service": "backend-jvm", "signals": steady}]}) == {}
    request = {"stages": [{"steps": [{"unit": "backend-jvm", "fault": "heap", "dose": 300, "seconds": 600}]}]}
    assert gen.clamp(request, {}, max_seconds=120) == [] and request["stages"][0]["steps"][0]["seconds"] == 120


def test_without_the_heap_fault_allowed_heap_pressure_is_only_an_effect():
    out = gen.generate(HEAP_REPORT, _heap_profile(("cpu", "memory", "kill", "stop")))
    assert out["scenarios"] == []
