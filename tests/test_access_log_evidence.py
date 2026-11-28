"""Gateway access logs as a second entry-point source: profile, aggregate-only Loki reads and the cross-check."""
import io
import json
import urllib.parse

import pytest

from chaosgen.ingestion import host_evidence, system_profiles
from tests.test_k8s_profile_evidence import START, SchoolPrometheus, monolith

OUTAGE_FROM, OUTAGE_TO = START + 600, START + 900   # gateway logs 502s for these five minutes
GATEWAY = {"name": "gateway-log", "namespace": "lab-monolith", "container": "gateway", "status_field": "status",
           "entry_point": "petclinic-http"}


def school(**extra):
    profile = monolith(access_logs=[GATEWAY])
    return {**profile, "loki_url": "https://127.0.0.1:19290",
            "loki_tls_server_name": "loki-query.lab-obs-monolith.svc", **extra}


class LokiOpener:
    """Answers Loki range queries like the school gateway log: 4 requests/s, 502s during the outage."""

    def __init__(self, outage=True):
        self.urls, self.outage = [], outage

    def open(self, url, timeout):
        self.urls.append(url)
        params = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        query = params["query"]
        if url.split("?")[0].endswith("/query"):
            body = {"status": "success", "data": {"resultType": "vector", "result": [{"metric": {}, "value": [0, "3600"]}]}}
            return io.BytesIO(json.dumps(body).encode())
        start, end = int(params["start"]) // 10**9, int(params["end"]) // 10**9
        values = []
        for t in range(start // 60 * 60, end + 1, 60):
            down = self.outage and OUTAGE_FROM < t <= OUTAGE_TO
            count = 240 if "5.." not in query and "4.." not in query else (240 if down and "5.." in query else 0)
            if count:
                values.append([t, str(count)])
        result = [{"metric": {}, "values": values}] if values else []
        return io.BytesIO(json.dumps({"status": "success", "data": {"resultType": "matrix", "result": result}}).encode())


def loki(opener):
    return host_evidence.Loki("https://127.0.0.1:19290", opener)


class QuietAppPrometheus(SchoolPrometheus):
    """The app's own metrics never show a server error."""

    def get(self, path, params, cap=None):
        body = super().get(path, params, cap)
        if "SERVER_ERROR" in params["query"]:
            for row in body["data"]["result"]:
                row["values"] = [[t, "0"] for t, _ in row["values"]]
        return body


class SilentAppPrometheus(SchoolPrometheus):
    """The app is down: its HTTP metrics stop."""

    def get(self, path, params, cap=None):
        body = super().get(path, params, cap)
        if "http_server_requests" in params["query"]:
            body["data"]["result"] = []
        return body


def test_access_logs_build_a_loki_source_with_the_gateway_login():
    profile, _ = system_profiles.from_connect_profile("kubernetes", school())
    log = profile.access_logs[0]
    assert log.selector == {"container": "gateway", "namespace": "lab-monolith"} and log.entry_point == "petclinic-http"
    assert profile.log_source.origin == "https://127.0.0.1:19290"
    assert profile.log_source.tls_server_name == "loki-query.lab-obs-monolith.svc"
    assert profile.log_source.username == profile.source.username


def test_profiles_without_access_logs_keep_their_digest():
    _, before = system_profiles.from_connect_profile("kubernetes", monolith())
    _, after = system_profiles.from_connect_profile("kubernetes", {**monolith(access_logs=[]), "loki_url": "https://127.0.0.1:1"})
    assert before == after


@pytest.mark.parametrize("change, words", [
    ({"loki_url": ""}, "Loki"),
    ({"loki_url": "https://10.8.102.53:443"}, "loopback"),
    ({"telemetry": monolith(access_logs=[{**GATEWAY, "entry_point": "nope"}])["telemetry"]}, "entry point"),
    ({"telemetry": monolith(access_logs=[{**GATEWAY, "status_field": "status | line_format"}])["telemetry"]}, "JSON key"),
])
def test_unsafe_or_dangling_access_logs_are_refused(change, words):
    with pytest.raises(ValueError) as caught:
        system_profiles.from_connect_profile("kubernetes", school(**change))
    assert words in system_profiles.problem(caught.value)


def test_loki_client_sends_only_aggregate_counts():
    opener = LokiOpener()
    client = loki(opener)
    for query in ('{namespace="lab-monolith"}', 'count_over_time({namespace="lab-monolith"}[1m])',
                  'sum by (msg) (rate({namespace="lab-monolith"}[1m]))'):
        with pytest.raises(ValueError, match="aggregate"):
            client.get("/loki/api/v1/query", {"query": query})
    with pytest.raises(ValueError, match="endpoints"):
        client.get("/loki/api/v1/query_range/../tail", {"query": "sum(count_over_time({a=\"b\"}[1m]))"})
    assert opener.urls == []


def test_access_log_queries_split_status_classes():
    profile, _ = system_profiles.from_connect_profile("kubernetes", school())
    queries = host_evidence.access_log_queries(profile.access_logs[0])
    assert all(q.startswith("sum(count_over_time(") for q in queries.values())
    assert 'json st="status"' in queries["request_rate"] and '__error__=""' in queries["request_rate"]
    assert 'st=~"5.."' in queries["error_rate"] and 'st=~"4.." ' in queries["client_error_rate"]


def test_gateway_errors_the_app_metrics_missed_are_impact_and_flagged():
    profile, digest = system_profiles.from_connect_profile("kubernetes", school())
    report, _ = host_evidence.collect(profile, digest, 30, 2, START, 120, prom=QuietAppPrometheus(), loki=loki(LokiOpener()))
    json.dumps(report, allow_nan=False)
    windows = [w for w in report["user_impact"]["windows"] if w["service"] == "gateway-log"]
    assert [(w["signal"], w["minutes"]) for w in windows] == [("error_rate", 5)]
    check = report["log_cross_check"][0]
    assert check["status"] == "agree" and check["error_rate_minutes_only_in_logs"] == 5
    assert check["client_error_rate_minutes_only_in_logs"] == 0
    assert "logs" not in report["unavailable_inputs"]


def test_app_down_shows_as_metrics_missing_while_the_gateway_still_reports():
    profile, digest = system_profiles.from_connect_profile("kubernetes", school())
    report, _ = host_evidence.collect(profile, digest, 30, 2, START, 120, prom=SilentAppPrometheus(), loki=loki(LokiOpener()))
    check = report["log_cross_check"][0]
    assert check["status"] == "metrics_missing" and check["metric_requests_per_second"] is None
    assert check["log_requests_per_second"] == pytest.approx(4.0)
    assert any(w["service"] == "gateway-log" for w in report["user_impact"]["windows"])


def test_quiet_gateway_and_profile_without_access_logs():
    profile, digest = system_profiles.from_connect_profile("kubernetes", school())
    report, _ = host_evidence.collect(profile, digest, 30, 2, START, 120, prom=QuietAppPrometheus(),
                                      loki=loki(LokiOpener(outage=False)))
    assert not [w for w in report["user_impact"]["windows"] if w["service"] == "gateway-log"]
    assert report["log_cross_check"][0]["error_rate_minutes_only_in_logs"] == 0
    plain, plain_digest = system_profiles.from_connect_profile("kubernetes", monolith())
    report, _ = host_evidence.collect(plain, plain_digest, 30, 2, START, 120, prom=SchoolPrometheus())
    assert "log_cross_check" not in report and "logs" in report["unavailable_inputs"]
