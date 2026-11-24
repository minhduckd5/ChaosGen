"""Fake HTTP connections only; no lab reads or local listeners."""
import json

import pytest

from chaosgen.ingestion.frozen_http import FrozenHTTPTransport


def transport(*, status=200, payload=None, headers=None, delay=0):
    ticks = [0.]
    calls = []
    body = json.dumps(payload or {"status": "success", "data": {"resultType": "vector", "result": []}}).encode()
    class Response:
        def __init__(self):
            self.status = status
            self.offset = 0
        def getheader(self, name, default=None):
            return (headers or {}).get(name, default)
        def read1(self, count):
            ticks[0] += delay
            chunk = body[self.offset:self.offset + count]
            self.offset += len(chunk)
            return chunk
        def isclosed(self):
            return self.offset >= len(body)
    class Socket:
        def __init__(self, response):
            self.response = response
        def settimeout(self, value):
            if self.response.isclosed():
                raise OSError("Socket closed after the final response bytes")
    class Connection:
        def __init__(self, host, port, timeout):
            assert host == "127.0.0.1" and port == 9090 and 0 < timeout <= 5
            self.response = Response()
            self.sock = Socket(self.response)
        def request(self, method, target, headers):
            calls.append((method, target))
        def connect(self):
            pass
        def getresponse(self):
            return self.response
        def close(self):
            calls.append("closed")
    specs = [("/api/v1/query", {"query": "up", "time": t}) for t in (1, 2)]
    client = FrozenHTTPTransport("http://127.0.0.1:9090", specs, clock=lambda: ticks[0],
                                 sleep=lambda seconds: ticks.__setitem__(0, ticks[0] + seconds),
                                 connection=Connection)
    return client, calls, ticks


def test_exact_gets_paced_and_consumed_once():
    client, calls, ticks = transport()
    for t in (1, 2):
        assert client.get("/api/v1/query", {"query": "up", "time": t})["status"] == "success"
    assert ticks[0] == .5
    assert [x[0] for x in calls if isinstance(x, tuple)] == ["GET", "GET"]
    assert all(r["completed"] for r in client.receipts)
    with pytest.raises(ValueError, match="consumed"):
        client.get("/api/v1/query", {"query": "up", "time": 1})


@pytest.mark.parametrize("origin", ["http://user:pass@127.0.0.1", "http://example.org", "file:///x",
                                    "http://127.0.0.1/", "http://127.0.0.1?x=1"])
def test_origin_boundary(origin):
    with pytest.raises(ValueError):
        FrozenHTTPTransport(origin, [("/api/v1/query", {"query": "up"})])


@pytest.mark.parametrize("case", ["redirect", "server_error", "large", "chunked_large", "slow", "gzip", "warning", "partial"])
def test_failed_response_has_no_retry(case):
    kwargs = {"redirect": {"status": 302}, "server_error": {"status": 500},
              "large": {"headers": {"Content-Length": str(2 * 2**20 + 1)}},
              "chunked_large": {"payload": {"padding": "x" * (2 * 2**20 + 1)}},
              "slow": {"delay": 6}, "gzip": {"headers": {"Content-Encoding": "gzip"}},
              "warning": {"payload": {"status": "success", "warnings": ["partial"],
                                      "data": {"resultType": "vector", "result": []}}},
              "partial": {"headers": {"Content-Length": "10000"}}}[case]
    client, calls, _ = transport(**kwargs)
    with pytest.raises((ValueError, TimeoutError)):
        client.get("/api/v1/query", {"query": "up", "time": 1})
    assert len(client.receipts) == 1 and not client.receipts[0]["completed"]
    assert calls[-1] == "closed"


def test_unregistered_path_or_expression_makes_zero_requests():
    client, calls, _ = transport()
    for path, params in [("/admin", {}), ("/api/v1/query", {"query": "other", "time": 1})]:
        with pytest.raises(ValueError, match="Unregistered"):
            client.get(path, params)
    assert calls == []


@pytest.mark.parametrize("case", ["bytes", "deadline", "concurrent"])
def test_operation_limits(case):
    client, calls, ticks = transport()
    if case == "bytes":
        client.total_bytes = 16 * 2**20 - 4
    elif case == "deadline":
        client.began = 0
        ticks[0] = 61
    else:
        client.lock.acquire()
    with pytest.raises((ValueError, TimeoutError)):
        client.get("/api/v1/query", {"query": "up", "time": 1})
    if case != "bytes":
        assert calls == []
