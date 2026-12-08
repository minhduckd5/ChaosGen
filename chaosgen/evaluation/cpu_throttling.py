"""CPU throttling per service: the share of CFS periods in which the pod hit its CPU limit, from cAdvisor.

A CPU limit that is too low lowers CPU *usage* (the pod is held back), so the increase-only usage gate cannot see it.
Track B (2026-12-04): productcatalogservice at 10m was throttled in 64-75 % of periods while its usage fell 8m -> 6m
and frontend p95 rose ~34x. Kept beside the frozen resource capture, like pod lifecycle, so the pinned capture,
its hashes and the frozen scorer are unchanged.
"""
from __future__ import annotations

import math

import pandas as pd

SCHEMA = "lab-cpu-throttling/1"
SIGNAL = "cpu_throttled"
UNIT = "share"
MINUTE = 60
MAX_SERVICES = 16
MAX_POINTS = 26 * 60
# Material floor: 10 % of periods throttled. Seven lab days before Track B (all 12 services, 1 min steps): healthy
# maxima 0-5.9 % (paymentservice), one isolated loadgenerator minute at 38 %, no other minute above 10 %.
FLOOR = 0.10
_FIELDS = {"schema", "source_provenance", "start", "end", "services"}


def load(document: dict) -> dict:
    if not isinstance(document, dict) or document.get("schema") != SCHEMA or set(document) != _FIELDS:
        raise ValueError("CPU throttling evidence must match the supported schema")
    start, end = document["start"], document["end"]
    if type(start) is not int or type(end) is not int or start % MINUTE or end % MINUTE or not start < end:
        raise ValueError("CPU throttling evidence needs ordered minute-aligned bounds")
    provenance = document["source_provenance"]
    if not isinstance(provenance, str) or not provenance.strip():
        raise ValueError("CPU throttling source provenance is required")
    services = document["services"]
    if not isinstance(services, dict) or len(services) > MAX_SERVICES:
        raise ValueError("CPU throttling evidence must name at most 16 services")
    for name, points in services.items():
        if not isinstance(name, str) or not isinstance(points, list) or len(points) > MAX_POINTS:
            raise ValueError("CPU throttling service rows are invalid")
        previous = None
        for point in points:
            if (not isinstance(point, list) or len(point) != 2 or type(point[0]) is not int
                    or point[0] % MINUTE or not start < point[0] <= end or (previous is not None and point[0] <= previous)
                    or not isinstance(point[1], (int, float)) or not math.isfinite(point[1]) or not 0 <= point[1] <= 1):
                raise ValueError("CPU throttling points must be ordered minute ends with a share between 0 and 1")
            previous = point[0]
    return {"provenance": provenance, "start": start, "end": end, "services": services}


def series(throttling: dict, service: str) -> pd.Series:
    """The service's share by minute end; a minute with no CFS periods (no pod, no limit) is absent."""
    points = throttling["services"].get(service, [])
    return pd.Series({t: float(v) for t, v in points}, dtype=float)
