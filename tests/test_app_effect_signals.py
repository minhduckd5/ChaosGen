"""Fault effect from the target's own scrape, for observers without kube-state-metrics, cAdvisor or client spans.

Synthetic series only; no Prometheus."""

import pytest

from chaosgen.evaluation import observed_effect as effect

SINCE = 10_000.0


def _series(before, after):
    return ([(SINCE - 15 * (len(before) - i), v) for i, v in enumerate(before)]
            + [(SINCE + 15 * i, v) for i, v in enumerate(after)])


def _reader(by_signal, faults):
    """Answers each query with the series of the signal it belongs to; unknown queries have no data."""
    network = set(faults) <= effect.NETWORK_FAULTS
    signals = effect.network_queries("lab", "application", faults) if network else effect.queries("lab", "application")
    by_query = {query: by_signal[signal] for signal, query in signals.items() if signal in by_signal}
    return lambda url, query, start, end: by_query.get(query, [])


def _measure(by_signal, faults):
    return effect.measure_effect("http://p.invalid", "lab", "application", faults, SINCE, SINCE + 60,
                                 read=_reader(by_signal, faults))


QUIET = [0.003, 0.0031, 0.0029, 0.003, 0.0032, 0.003, 0.0028, 0.003]


def test_added_latency_shows_as_a_slower_scrape():
    result = _measure({"scrape_latency": _series(QUIET, [0.154, 0.153, 0.003])}, ["network_latency"])
    assert result["status"] == "observed"
    assert "scrape of application rose from 3 to 154 ms" in result["detail"]


def test_one_slow_scrape_is_not_an_effect():
    result = _measure({"scrape_latency": _series(QUIET, [0.154, 0.003, 0.003])}, ["network_latency"])
    assert result["status"] == "none" and "scrape time of application" in result["detail"]


def test_a_measured_scrape_time_drops_the_missing_caller_metric_note():
    result = _measure({"scrape_latency": _series(QUIET, QUIET[:3])}, ["network_latency"])
    assert "no caller latency metric" not in result["detail"]


def test_a_killed_pod_shows_as_fewer_pods_answering_the_scrape():
    result = _measure({"scrape": _series([1] * 8, [0, 0, 1])}, ["process_kill"])
    assert result["status"] == "observed" and "fell from 1 to 0" in result["detail"]


def test_a_target_the_observer_does_not_scrape_is_not_measured():
    result = _measure({"scrape": _series([0] * 8, [0, 0, 0])}, ["process_kill"])
    assert result["status"] == "not_measured"


def test_cpu_stress_shows_in_the_cpu_the_app_reports():
    result = _measure({"app_cpu": _series([0.006, 0.0062, 0.0058, 0.006] * 2, [0.21, 0.2, 0.006])},
                      ["resource_exhaustion"])
    assert result["status"] == "observed" and "CPU the app reports rose from 0.6% to 21.0%" in result["detail"]


@pytest.mark.parametrize("faults", [["process_kill"], ["network_latency"]])
def test_server_errors_from_none_are_an_effect(faults):
    result = _measure({"errors": _series([0.0] * 8, [0.4, 0.5, 0.0])}, faults)
    assert result["status"] == "observed" and "server errors rose from 0.00 to 0.50" in result["detail"]


def test_queries_select_only_the_targets_own_pods():
    pods = 'namespace="lab",pod=~"application-[a-z0-9]+-[a-z0-9]{5}|application-[0-9]+"'
    assert effect.network_queries("lab", "application", ["packet_loss"])["scrape_latency"] == \
        f"max(scrape_duration_seconds{{{pods}}})"
    assert effect.queries("lab", "application")["scrape"] == f"sum(up{{{pods}}}) or 0 * count(up)"
