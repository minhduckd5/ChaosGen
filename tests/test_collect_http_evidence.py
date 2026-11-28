import json

import pytest

from scripts import collect_http_evidence as collector


class Reply:
    def __init__(self, body):
        self.body = json.dumps(body).encode()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, limit):
        return self.body[:limit]


class Opener:
    def __init__(self, rows_by_signal, **extra):
        self.rows, self.extra, self.urls = rows_by_signal, extra, []

    def open(self, url, timeout):
        self.urls.append(url)
        signal = ("latency" if "histogram_quantile" in url or "latency" in url else "x")
        body = {"status": "success", "data": {"resultType": "matrix", "result": self.rows}, **self.extra}
        return Reply(body)


ROWS = [{"metric": {"service_name": "frontend"},
         "values": [[3660, "9"], [3960, "1.5"], [4020, "NaN"], [4080, "2"]]}]


def test_collect_drops_nan_minutes_and_validates():
    document = collector.collect("http://prom.invalid:9090", 4020, 4140, "p", opener=Opener(ROWS))
    series = document["services"]["frontend"]
    assert series["latency_p95"] == [[3960, 1.5], [4080, 2.0]]
    assert document["support_start"] == 3660 and document["analysis_end"] == 4140


def test_collect_requests_read_only_range_queries_only():
    opener = Opener(ROWS)
    collector.collect("http://prom.invalid:9090", 4020, 4140, "p", opener=opener)
    # request rate, 5xx, 4xx, latency
    assert len(opener.urls) == 4 and all("/api/v1/query_range?" in url for url in opener.urls)


@pytest.mark.parametrize("start,end", [(4021, 4140), (4140, 4020), (0, 8 * 24 * 3600)])
def test_collect_rejects_bad_windows(start, end):
    with pytest.raises(ValueError):
        collector.collect("http://prom.invalid:9090", start, end, "p", opener=Opener(ROWS))


def test_collect_fails_on_warnings_or_unnamed_series():
    with pytest.raises(ValueError, match="failed or warned"):
        collector.collect("http://prom.invalid:9090", 4020, 4140, "p", opener=Opener(ROWS, warnings=["x"]))
    with pytest.raises(ValueError, match="service name"):
        collector.collect("http://prom.invalid:9090", 4020, 4140, "p",
                          opener=Opener([{"metric": {}, "values": []}]))
    with pytest.raises(ValueError, match="No entry-point series"):
        collector.collect("http://prom.invalid:9090", 4020, 4140, "p", opener=Opener([]))
