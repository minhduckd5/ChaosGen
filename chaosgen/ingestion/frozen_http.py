"""Bounded GET-only transport for explicitly registered frozen numeric queries."""
from __future__ import annotations

import http.client
import ipaddress
import json
import math
import threading
import time
from collections import Counter
from urllib.parse import urlencode, urlsplit


class FrozenHTTPTransport:
    """One operation, one pinned IP origin, exact requests, no ambient proxies or retries."""

    def __init__(self, origin, requests, *, clock=time.monotonic, sleep=time.sleep,
                 connection=None):
        parsed = urlsplit(origin)
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or parsed.path or parsed.query or parsed.fragment):
            raise ValueError("A credential-free HTTP origin without a path is required")
        # DNS resolution has no portable total deadline; the approved lab uses a literal IP.
        ipaddress.ip_address(parsed.hostname)
        self.host, self.port = parsed.hostname, parsed.port
        self.connection = connection or (http.client.HTTPSConnection if parsed.scheme == "https"
                                         else http.client.HTTPConnection)
        self.allowed = Counter((path, urlencode(params)) for path, params in requests)
        if (not self.allowed or sum(self.allowed.values()) > 32
                or any(path not in {"/api/v1/query", "/api/v1/query_range"}
                       for path, _ in self.allowed)):
            raise ValueError("At most 32 registered Prometheus GET requests required")
        self.clock, self.sleep = clock, sleep
        self.began = None
        self.last_start = None
        self.remaining = self.allowed.copy()
        self.total_bytes = 0
        self.receipts = []
        self.lock = threading.Lock()

    def get(self, path, params, *, timeout_seconds=5):
        key = path, urlencode(params)
        if self.remaining[key] <= 0:
            raise ValueError("Unregistered or already consumed Prometheus GET request")
        if not math.isfinite(timeout_seconds) or not 0 < timeout_seconds <= 5:
            raise ValueError("A deadline of at most five seconds is required")
        if not self.lock.acquire(blocking=False):
            raise ValueError("Concurrent collection is refused")
        try:
            if self.remaining[key] <= 0:
                raise ValueError("Already consumed Prometheus GET request")
            now = self.clock()
            if self.began is None:
                self.began = now
            deadline = min(now + timeout_seconds, self.began + 60)
            if self.last_start is not None:
                delay = max(0, self.last_start + .5 - now)
                if now + delay >= deadline:
                    raise TimeoutError("Prometheus pacing exceeds the remaining deadline")
                self.sleep(delay)
            def remaining():
                value = deadline - self.clock()
                if value <= 0:
                    raise TimeoutError("Prometheus GET exceeded its total deadline")
                return value
            self.remaining[key] -= 1
            self.last_start = self.clock()
            target = path + "?" + key[1]
            receipt = {"method": "GET", "path": path, "target_bytes": len(target.encode()),
                       "status": None, "bytes": 0, "completed": False}
            self.receipts.append(receipt)
            conn = self.connection(self.host, self.port, timeout=remaining())
            try:
                conn.connect()
                stream_socket = conn.sock
                conn.request("GET", target, headers={"Accept": "application/json",
                                                    "Accept-Encoding": "identity", "Connection": "close"})
                if stream_socket is not None:
                    stream_socket.settimeout(remaining())
                response = conn.getresponse()
                receipt["status"] = response.status
                if response.status != 200:
                    raise ValueError(f"Prometheus GET refused with HTTP {response.status}; no retry or redirect")
                if response.getheader("Content-Encoding", "identity").lower() != "identity":
                    raise ValueError("Compressed Prometheus responses are refused")
                content_length = response.getheader("Content-Length")
                if content_length is not None and not 0 <= int(content_length) <= 2 * 2**20:
                    raise ValueError("Prometheus response exceeds its two MiB limit")
                chunks = []
                while True:
                    if stream_socket is not None:
                        stream_socket.settimeout(remaining())
                    # read1 returns after one buffered/raw read so slow streaming cannot reset the deadline.
                    chunk = response.read1(min(65536, 2 * 2**20 + 1 - receipt["bytes"]))
                    remaining()
                    receipt["bytes"] += len(chunk)
                    self.total_bytes += len(chunk)
                    if receipt["bytes"] > 2 * 2**20 or self.total_bytes > 16 * 2**20:
                        raise ValueError("Prometheus response exceeds its byte budget")
                    if not chunk:
                        break
                    chunks.append(chunk)
                    if response.isclosed():
                        break
                if content_length is not None and receipt["bytes"] != int(content_length):
                    raise ValueError("Incomplete Prometheus response")
                value = json.loads(b"".join(chunks))
                if (not isinstance(value, dict) or value.get("status") != "success"
                        or value.get("warnings") or value.get("infos")
                        or value.get("data", {}).get("resultType") != (
                            "matrix" if path.endswith("query_range") else "vector")
                        or not isinstance(value["data"].get("result"), list)):
                    raise ValueError("Complete Prometheus numeric results required")
                remaining()
                receipt["completed"] = True
                return value
            except (OSError, http.client.HTTPException) as exc:
                raise ValueError("Prometheus GET transport failed; no retry was attempted") from exc
            finally:
                conn.close()
                receipt["elapsed_seconds"] = self.clock() - self.last_start
        finally:
            self.lock.release()
