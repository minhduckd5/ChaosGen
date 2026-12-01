"""Kubernetes container units (cAdvisor): any runtime, found by namespace and workload, pod name as identity."""
import json
import math
import re

import pytest

from chaosgen.ingestion import host_evidence, system_profiles

PROFILE = "c0a7a1e2b3c4"
START = 1_795_000_020 // 60 * 60
REPLACED_AT = START + 600             # cart-a is replaced by cart-b ten minutes into the observation
RESTART_AT = START + 1200             # cart-b's container restarts twenty minutes in
STEP_FROM, STEP_TO = START + 300, START + 600


def boutique(**telemetry) -> dict:
    base = {"enabled": True, "scrape_interval_seconds": 15, "rate_window": "1m", "retention_days": 8, "baseline_hours": 2,
            "error_floor_per_minute": 0.5,
            "units": [{"name": "cartservice", "resources": "container", "namespace": "default", "workload": "cartservice"}],
            "entry_points": []}
    return {"profile_id": PROFILE, "name": "boutique", "architecture": "microservices",
            "prometheus_url": "http://127.0.0.1:19500", "telemetry": {**base, **telemetry}}


def test_container_unit_is_found_by_namespace_and_workload_only():
    profile, digest = system_profiles.from_connect_profile("kubernetes", boutique())
    unit = profile.units[0]
    assert (unit.resources, unit.workload, unit.selector) == ("container", "cartservice", {"namespace": "default"})
    assert len(digest) == 64
    jvm = system_profiles._unit({"name": "app", "resources": "jvm_actuator", "job": "app", "namespace": "lab"}, False)
    assert "workload" not in jvm        # JVM and host units keep their earlier dict, so their digests do not move


@pytest.mark.parametrize("unit, message", [
    ({"name": "cart", "resources": "container", "namespace": "default"}, "workload"),
    ({"name": "cart", "resources": "container", "namespace": "default", "workload": "Cart Service"}, "workload"),
    ({"name": "cart", "resources": "node_exporter", "job": "n", "namespace": "default"}, "cAdvisor"),
])
def test_container_units_are_validated(unit, message):
    with pytest.raises(ValueError) as caught:
        system_profiles.from_connect_profile("kubernetes", boutique(units=[unit]))
    assert message in system_profiles.problem(caught.value)


def test_container_units_need_a_kubernetes_profile():
    from tests.test_host_evidence import plan12_host

    host = plan12_host()
    host["telemetry"]["units"].append({"name": "cart", "resources": "container", "namespace": "x", "workload": "cart"})
    with pytest.raises(ValueError, match="Kubernetes profile"):
        system_profiles.from_host_profile(host)


def test_queries_count_each_container_once_and_skip_the_pod_cgroup():
    unit = system_profiles.Unit(name="cart", resources="container", workload="cartservice", selector={"namespace": "default"})
    queries = host_evidence.resource_queries(unit, "2m")
    assert queries["container_cpu"] == ('sum(max by (pod, container) (rate(container_cpu_usage_seconds_total{namespace="default",'
                                        'pod=~"^cartservice-([a-z0-9]{6,10}-[a-z0-9]{5}|[0-9]+)$",container!=""}[2m])))')
    assert queries["container_rx_bytes"].startswith("sum(max by (pod, interface) (rate(container_network_receive_bytes_total")
    assert host_evidence.identity_query(unit).startswith("max by (pod) (container_start_time_seconds")
    assert host_evidence.presence_query(unit).startswith("(count(max by (pod) (container_start_time_seconds")
    pattern = re.search(r'pod=~"([^"]+)"', queries["container_memory"]).group(1)
    assert [bool(re.match(pattern, p)) for p in ("cartservice-776d548597-h9h4d", "cartservice-0", "cartservice-v2-0")] == [True, True, False]


def _value(query, t):
    wobble = 1 + 0.02 * math.sin(t / 600)
    if "container_cpu_usage_seconds_total" in query:
        return (0.18 if STEP_FROM < t <= STEP_TO else 0.01) * wobble
    if "container_memory_working_set_bytes" in query:
        return 70e6 * wobble
    if "throttled" in query:
        return 0.0
    if "container_network" in query:
        return 1500.0 * wobble
    raise AssertionError("unexpected query " + query)


class ClusterPrometheus:
    def get(self, path, params, cap=None):
        query = params["query"]
        ticks = range(params["start"] // 60 * 60, params["end"] + 1, 60)
        if query.startswith("max by (pod) (container_start_time_seconds"):
            result = [
                {"metric": {"pod": "cartservice-776d548597-aaaaa"}, "values": [[t, "1790000000"] for t in ticks if t < REPLACED_AT]},
                {"metric": {"pod": "cartservice-776d548597-bbbbb"},
                 "values": [[t, "1790000600" if t < RESTART_AT else "1790001200"] for t in ticks if t >= REPLACED_AT]},
            ]
            result = [row for row in result if row["values"]]
        else:
            result = [{"metric": {}, "values": [[t, str(_value(query, t))] for t in ticks]}]
        return {"status": "success", "data": {"resultType": "matrix", "result": result}}


def test_a_native_workload_is_triaged_with_its_replacement_and_restart():
    profile, digest = system_profiles.from_connect_profile("kubernetes", boutique())
    report, _window = host_evidence.collect(profile, digest, 30, 2, START, 120, prom=ClusterPrometheus())
    json.dumps(report, allow_nan=False)
    row = report["services"][0]
    assert row["service"] == "cartservice" and report["resource_scope"] == "pod"
    assert row["namespace"] == PROFILE and row["kubernetes_namespace"] == "default"
    assert set(row["signals"]) == {"container_cpu", "container_memory", "container_throttled", "container_rx_bytes", "container_tx_bytes"}
    assert row["signals"]["container_cpu"]["unit"] == "cores"
    assert row["pod_lifecycle"]["pods_seen"] == 2
    assert sorted(e["kind"] for e in row["pod_lifecycle"]["events"]) == ["replacement", "restart"]
    assert {"container_cpu", "pod_lifecycle"} <= {d["signal"] for d in row["triage"]["deviations"]}
