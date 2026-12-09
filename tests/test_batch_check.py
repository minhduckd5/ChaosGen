"""Batch check: every problem reported at once, nothing injected. The gate is a fake; no cluster."""

from __future__ import annotations

import copy

import pytest

from chaosgen.evaluation.batch_check import MAX_BATCH_SECONDS, check_batch

CHECK = {"expectations": [{"type": "prometheus_threshold", "query": 'ready{deployment="cart"}', "threshold": 1}],
         "abort_if": {"query": "others_unready", "op": ">", "threshold": 0}}


def _step(name="cart", fault=None, **target):
    return {"name": f"{name}-step", "target": {"type": "service", "name": name, "namespace": "default", **target},
            "faults": [fault or {"fault_type": "process_kill", "duration": "30s"}]}


def _batch(*stages, gap=30):
    return {"name": "checkout-degradation", "gap_seconds": gap, "stages": [{"steps": list(s)} for s in stages]}


def _gate(check=CHECK, reason=None):
    seen = []

    def gate(experiment):
        seen.append(experiment)
        experiment.steady_state_check = copy.deepcopy(check)
        return reason
    gate.seen = seen
    return gate


def _blast(experiment):
    if experiment.target.namespace == "kube-system":
        raise ValueError("Safety Violation: Target namespace 'kube-system' is blocked.")


def _run(payload, gate=None):
    return check_batch(payload, gate=gate or _gate(), blast=_blast)


def _failed(report):
    return {(c["where"], c["check"]) for c in report["checks"] if c["status"] == "fail"}


def test_valid_chain_has_a_plan_with_timing_and_a_content_id():
    latency = {"fault_type": "network_latency", "duration": "1m", "latency": "100ms", "jitter": "10ms"}
    report = _run(_batch([_step("cart")], [_step("checkout", latency)]))
    assert report["valid"] and len(report["content_id"]) == 64 and not _failed(report)
    assert [(s["stage"], s["mode"], s["starts_at_seconds"]) for s in report["plan"]] == [(1, "chain", 0), (2, "chain", 60)]
    second = report["plan"][1]["steps"][0]
    assert (second["target"], second["kind"], second["params"]["latency"]) == ("default/checkout", "NetworkChaos", "100ms")
    assert report["estimated_seconds"] == 120


def test_every_problem_is_reported_at_once_and_nothing_gets_an_id():
    report = _run(_batch(
        [_step("cart", {"fault_type": "process_kill", "duration": "abc"})],
        [_step("checkout", {"fault_type": "process_kill", "duration": "200s"})],
        [_step("ads", {"fault_type": "network_latency", "duration": "30s"})],
        [_step("node", {"fault_type": "node_failure", "duration": "30s"})],
        [_step("db", {"fault_type": "resource_exhaustion", "duration": "30s", "cpu_percent": 0})],
        [_step("dns", namespace="kube-system")],
    ))
    assert not report["valid"] and report["content_id"] is None
    assert {("stage 1 step 1", "duration"), ("stage 2 step 1", "duration"), ("stage 3 step 1", "params"),
            ("stage 4 step 1", "actuator"), ("stage 5 step 1", "params"),
            ("stage 6 step 1", "blast_radius")} <= _failed(report)


def test_gate_refusal_and_missing_abort_condition_fail():
    assert ("stage 1 step 1", "gate") in _failed(_run(_batch([_step()]), _gate(reason="readiness_state='requires_setup'")))
    no_abort = {k: v for k, v in CHECK.items() if k != "abort_if"}
    assert ("stage 1 step 1", "abort_if") in _failed(_run(_batch([_step()]), _gate(no_abort)))


def test_a_crashing_probe_is_a_failed_check_not_a_pass():
    def gate(experiment):
        raise RuntimeError("probe timed out")
    report = _run(_batch([_step()]), gate)
    gate_check = next(c for c in report["checks"] if c["check"] == "gate")
    assert not report["valid"] and gate_check["status"] == "fail" and "probe timed out" in gate_check["detail"]


def test_gate_runs_on_a_copy():
    payload = _batch([_step()])
    gate = _gate()
    _run(payload, gate)
    assert "steady_state_check" not in payload["stages"][0]["steps"][0]
    assert gate.seen[0].steady_state_check == CHECK


def test_parallel_needs_two_services_and_is_not_armable_yet():
    same = _run(_batch([_step("cart"), _step("cart")]))
    assert ("stage 1", "distinct_services") in _failed(same)
    two = _run(_batch([_step("cart"), _step("checkout")]))
    assert two["valid"] and two["plan"][0]["mode"] == "parallel"
    assert not [c for c in two["checks"] if c["status"] == "warn"]  # parallel stages can be armed


@pytest.mark.parametrize("payload", [
    _batch([_step(f"s{i}") for i in range(21)]),                     # over the hard ceiling of 20 in parallel
    {**_batch([_step()]), "surprise": True},                         # unknown key
    {**_batch([_step()]), "name": "Not A Name"},
    _batch(*[[_step()]] * 51),                                       # over the hard ceiling of 50 stages
    {"name": "empty", "stages": []},
])
def test_schema_errors_are_reported_without_running_the_gate(payload):
    gate = _gate()
    report = _run(payload, gate)
    assert not report["valid"] and report["checks"] and {c["check"] for c in report["checks"]} == {"schema"}
    assert gate.seen == []


def test_one_step_with_two_faults_is_refused():
    step = _step()
    step["faults"].append({"fault_type": "process_kill", "duration": "30s"})
    assert ("stage 1 step 1", "single_fault") in _failed(_run(_batch([step])))


def test_total_time_is_bounded():
    long = {"fault_type": "process_kill", "duration": "2m"}
    report = _run(_batch(*[[_step(f"svc{i}", long)] for i in range(8)], gap=60))
    assert ("batch", "total_time") in _failed(report) and report["estimated_seconds"] > MAX_BATCH_SECONDS


def test_content_id_changes_with_order_and_parameters():
    a, b = _step("cart"), _step("checkout")
    ids = {_run(_batch([a], [b]))["content_id"], _run(_batch([b], [a]))["content_id"],
           _run(_batch([a], [_step("checkout", {"fault_type": "process_kill", "duration": "40s"})]))["content_id"]}
    assert len(ids) == 3 and _run(_batch([a], [b]))["content_id"] in ids


def test_parallel_and_stage_limits_follow_settings():
    from chaosgen.config.settings import BatchSettings

    three = _batch([_step("a"), _step("b"), _step("c")])
    assert _run(three)["valid"]  # the default allows 3 at once
    tight = BatchSettings(max_parallel_faults=2, max_stages=2, max_batch_seconds=60, max_memory_mib=128)
    report = check_batch(three, gate=_gate(), blast=_blast, limits=tight)
    assert ("stage 1", "parallel_limit") in _failed(report)
    report = check_batch(_batch([_step("a")], [_step("b")], [_step("c")]), gate=_gate(), blast=_blast, limits=tight)
    assert {("batch", "stages"), ("batch", "total_time")} <= _failed(report)
    memory = _batch([_step("a", {"fault_type": "resource_exhaustion", "duration": "30s", "memory_bytes": "256Mi"})])
    report = check_batch(memory, gate=_gate(), blast=_blast, limits=tight)
    assert "over the 128Mi limit" in next(c["detail"] for c in report["checks"] if c["check"] == "params")


def test_settings_put_validates_and_keeps_batch_limits(tmp_path, monkeypatch):
    from chaosgen.config.settings import ChaosGenSettings

    parsed = ChaosGenSettings.model_validate({"batch": {"max_parallel_faults": 5, "max_memory_mib": 1024}})
    assert (parsed.batch.max_parallel_faults, parsed.batch.max_memory_mib, parsed.batch.max_stages) == (5, 1024, 10)
    with pytest.raises(Exception):
        ChaosGenSettings.model_validate({"batch": {"max_parallel_faults": 0}})


LATENCY_30S = {"fault_type": "network_latency", "duration": "30s", "latency": "100ms"}


def _latency_check(rate, fault=LATENCY_30S):
    def call_rate(name):
        if isinstance(rate, Exception):
            raise rate
        return rate
    report = check_batch(_batch([_step("email", fault)]), gate=_gate(), blast=_blast, call_rate=call_rate)
    return report, [c for c in report["checks"] if c["check"] == "call_traffic"]


def test_a_latency_fault_too_short_for_the_call_rate_warns_with_a_duration_and_stays_valid():
    report, [row] = _latency_check(0.096)  # emailservice, live: about 5.8 calls a minute
    assert report["valid"] and row["status"] == "warn"
    assert row["detail"] == ("only about 2.9 calls to email in 30s (5.8/min), too few to show the delay; "
                             "use at least 45s")


def test_enough_calls_pass_and_a_quiet_or_unreadable_target_only_warns():
    _, [busy] = _latency_check(2.7)
    assert busy["status"] == "pass" and busy["detail"].startswith("about 81 calls to email in 30s")
    _, [silent] = _latency_check(None)
    assert silent["status"] == "warn" and silent["detail"] == (
        "no caller records calls to email, so the delay shows only in the observer's own scrape time of email, "
        "which needs the observer to scrape email's pods")
    _, [rare] = _latency_check(0.01)
    assert rare["status"] == "warn" and rare["detail"].endswith("even 120s is too short, pick a busier target")
    report, [down] = _latency_check(ConnectionError("prometheus down"))
    assert report["valid"] and down["status"] == "warn" and "could not be read (ConnectionError)" in down["detail"]


def test_only_network_faults_judged_by_traffic_ask_for_the_call_rate():
    asked = []
    for fault in ({"fault_type": "process_kill", "duration": "30s"},
                  {"fault_type": "network_partition", "duration": "30s", "partition_target": "checkout"}):
        check_batch(_batch([_step("cart", fault)]), gate=_gate(), blast=_blast,
                    call_rate=lambda name: asked.append(name) or 1.0)
    assert asked == []  # a partition is confirmed by Chaos Mesh, not by traffic


def test_a_percentage_fault_counts_only_the_calls_it_hits():
    loss = {"fault_type": "packet_loss", "duration": "60s", "loss_percentage": 10}
    report, [row] = _latency_check(0.5, loss)  # 30 calls, 3 of them lost
    assert report["valid"] and row["status"] == "warn"
    assert row["detail"] == ("about 30 calls to email in 60s (30.0/min), only about 3.0 of them hit at 10%, "
                             "too few to show the lost packets; use at least 90s")
    _, [busy] = _latency_check(2.0, {**loss, "fault_type": "packet_corrupt", "loss_percentage": None,
                                     "corrupt_percentage": 10})
    assert busy == {**busy, "status": "pass",
                    "detail": "about 120 calls to email in 60s (120.0/min), about 12 of them hit at 10%"}
    _, [rare] = _latency_check(0.05, {"fault_type": "packet_duplicate", "duration": "30s", "duplicate_percentage": 5})
    assert rare["detail"].endswith("even 120s is too short, pick a busier target or a higher percentage")


def test_a_bandwidth_cap_reaches_every_call_and_a_silent_target_warns_without_latency_wording():
    cap = {"fault_type": "bandwidth_limit", "duration": "30s", "rate": "1mbps"}
    _, [row] = _latency_check(0.096, cap)
    assert row["detail"] == ("only about 2.9 calls to email in 30s (5.8/min), too few to show the limit; "
                             "use at least 45s")
    _, [silent] = _latency_check(None, cap)
    assert silent["status"] == "warn" and "cannot tell whether its traffic is enough to show the limit" in silent["detail"]


@pytest.mark.parametrize("fault, problem", [
    ({"fault_type": "process_kill", "duration": "30s", "repeat_every": "3s"}, "too often; at least 5s"),
    ({"fault_type": "process_kill", "duration": "30s", "repeat_every": "30s"}, "never repeats inside a 30s window"),
    ({"fault_type": "process_kill", "duration": "120s", "repeat_every": "5s"}, "24 kills is over the limit of 12"),
    ({"fault_type": "pod_failure", "duration": "30s", "repeat_every": "10s"}, "repeat_every is for pod and container kill"),
])
def test_a_repeat_interval_is_refused_when_it_would_not_do_what_it_says(fault, problem):
    report = _run(_batch([_step("cart", fault)]))
    assert not report["valid"] and any(problem in c["detail"] for c in report["checks"] if c["check"] == "params")


def test_the_plan_says_how_often_a_kill_really_happens():
    once = _run(_batch([_step("cart", {"fault_type": "process_kill", "duration": "30s"})]))
    assert once["plan"][0]["steps"][0]["kill_plan"] == "one pod kill at the start, then 30s of watching"
    again = _run(_batch([_step("cart", {"fault_type": "process_kill", "duration": "30s", "repeat_every": "10s"})]))
    assert again["valid"] and again["plan"][0]["steps"][0]["kill_plan"] == "3 pod kills, every 10s over 30s"
