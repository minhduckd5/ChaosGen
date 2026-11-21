"""Collect per-minute entry-point error, latency and traffic series for the evidence report.

Read-only: three bounded range queries against the pinned lab Prometheus. It writes a
lab-http-evidence/1 file that chaosgen.evaluation.http_evidence validates. It changes no
lab state and sends nothing to a model.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from chaosgen.evaluation.http_evidence import MAX_POINTS, MINUTE, SCHEMA, load  # noqa: E402
from chaosgen.ingestion.frozen_prometheus import SOURCE_APPROVAL_SHA256, load_source  # noqa: E402

HTTP = 'service_name="frontend"'
RPC = 'service_name="checkoutservice"'
HC, HB = "http_server_request_duration_seconds_count", "http_server_request_duration_seconds_bucket"
RC, RB = "rpc_server_call_duration_seconds_count", "rpc_server_call_duration_seconds_bucket"
REQUEST = f"(sum by (service_name) (rate({HC}{{{HTTP}}}[1m])) or sum by (service_name) (rate({RC}{{{RPC}}}[1m])))"
# Zero-fill so a healthy minute is an explicit zero and not a missing sample.
ERRORS = (f'(sum by (service_name) (rate({HC}{{{HTTP},http_response_status_code=~"5.."}}[1m]))'
          f' or sum by (service_name) (rate({RC}{{{RPC},rpc_response_status_code!="OK"}}[1m]))'
          f" or ({REQUEST} * 0))")
LATENCY = (f"(histogram_quantile(0.95, sum by (service_name, le) (rate({HB}{{{HTTP}}}[1m])))"
           f" or histogram_quantile(0.95, sum by (service_name, le) (rate({RB}{{{RPC}}}[1m]))))")
QUERIES = {"request_rate": REQUEST, "error_rate": ERRORS, "latency_p95": LATENCY}
MAX_RESPONSE = 4 * 1024 * 1024


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def collect(origin: str, start: int, end: int, provenance: str, *, opener=None) -> dict:
    if start % MINUTE or end % MINUTE or not 0 < end - start <= 7 * 24 * 3600:
        raise ValueError("Use a minute-aligned window of at most seven days")
    if (end - start) // MINUTE + 6 > MAX_POINTS:
        raise ValueError("Window exceeds the bounded point count")
    opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    services: dict[str, dict] = {}
    for signal, expression in QUERIES.items():
        query = urllib.parse.urlencode({"query": expression, "start": start - 360, "end": end,
                                        "step": MINUTE, "timeout": "10s"})
        with opener.open(origin.rstrip("/") + "/api/v1/query_range?" + query, timeout=15) as reply:
            raw = reply.read(MAX_RESPONSE + 1)
        if len(raw) > MAX_RESPONSE:
            raise ValueError("Prometheus response exceeds the read bound")
        body = json.loads(raw)
        if body.get("status") != "success" or body.get("warnings") or body["data"]["resultType"] != "matrix":
            raise ValueError("Prometheus query failed or warned")
        for row in body["data"]["result"]:
            name = row["metric"].get("service_name")
            if not isinstance(name, str) or name in ("", "None"):
                raise ValueError("Series without a service name")
            points = []
            for stamp, value in row["values"]:
                number = float(value)
                # histogram_quantile yields NaN for idle minutes; leave those minutes as gaps.
                if (math.isfinite(number) and number >= 0 and int(stamp) % MINUTE == 0
                        and start - 360 < int(stamp) <= end):
                    points.append([int(stamp), number])
            services.setdefault(name, {})[signal] = points
    if not services:
        raise ValueError("No entry-point series found for the window")
    document = {"schema": SCHEMA, "source_provenance": provenance, "support_start": start - 360,
                "analysis_start": start, "analysis_end": end, "services": services}
    load(document)  # fail here rather than in the report
    return document


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=int, required=True, help="UTC epoch seconds, minute aligned")
    parser.add_argument("--end", type=int, required=True, help="UTC epoch seconds, minute aligned")
    parser.add_argument("--provenance", default="verified-synthetic-lab-live-aggregate")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    source = load_source(ROOT, SOURCE_APPROVAL_SHA256)
    document = collect(source["origin"], args.start, args.end, args.provenance)
    args.out.write_text(json.dumps(document, separators=(",", ":"), allow_nan=False), encoding="utf-8")
    counts = {name: {k: len(v) for k, v in signals.items()} for name, signals in document["services"].items()}
    print(json.dumps({"out": str(args.out), "points": counts}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
