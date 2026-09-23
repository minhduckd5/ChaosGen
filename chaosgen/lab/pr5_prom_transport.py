"""PR5 Prometheus CPU transport — rate[2m] + timestamp(counter) freshness."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Optional

from chaosgen.lab.pr5_cpu_probe import (
    PROM_COUNTER_TIMESTAMP_QUERY,
    PROM_RATE_QUERY,
    CpuProbeErrorKind,
    CpuSample,
    CpuTransport,
    parse_prom_instant_sample,
)


def _prom_query(
    base_url: str,
    query: str,
    *,
    timeout_s: float,
) -> dict[str, Any]:
    url = f"{base_url.rstrip('/')}/api/v1/query?query={urllib.parse.quote(query)}"
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        return json.loads(resp.read().decode("utf-8"))


def make_prometheus_cpu_transport(
    *,
    prom_url: str,
    pod: str,
    rate_query: Optional[str] = None,
    timestamp_query: Optional[str] = None,
    query_fn: Optional[Callable[..., dict[str, Any]]] = None,
) -> CpuTransport:
    """Instant rate + separate timestamp(counter); freshness = counter scrape time."""
    rate_q = rate_query or PROM_RATE_QUERY.format(pod=pod)
    ts_q = timestamp_query or PROM_COUNTER_TIMESTAMP_QUERY.format(pod=pod)
    qfn = query_fn or (
        lambda query, timeout_s: _prom_query(prom_url, query, timeout_s=timeout_s)
    )

    def _call(*, timeout_s: float) -> CpuSample:
        try:
            rate_doc = qfn(rate_q, timeout_s)
            ts_doc = qfn(ts_q, timeout_s)
        except TimeoutError:
            raise
        except urllib.error.URLError as exc:
            raise TimeoutError(str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            return CpuSample(
                ok=False,
                cpu_cores=None,
                error_kind=CpuProbeErrorKind.REQUEST_FAILED.value,
                detail=str(exc),
            )
        if rate_doc.get("status") != "success" or ts_doc.get("status") != "success":
            return CpuSample(
                ok=False,
                cpu_cores=None,
                error_kind=CpuProbeErrorKind.REQUEST_FAILED.value,
                detail="prometheus status != success",
            )
        rate_result = (rate_doc.get("data") or {}).get("result") or []
        ts_result = (ts_doc.get("data") or {}).get("result") or []
        return parse_prom_instant_sample(
            rate_result=rate_result, timestamp_result=ts_result
        )

    return _call
