"""Corroborating user-facing evidence (errors, latency, traffic) for saved pod-resource captures.

The file holds per-minute entry-point series. It is separate from the frozen pod-resource
capture, whose fixed schema must stay unchanged. Impact is evaluated only against a
supplied historical reference from the same source; without one the status is explicit.
"""
from __future__ import annotations

import math
from typing import Sequence

import pandas as pd

SCHEMA = "lab-http-evidence/1"
MINUTE = 60
MIN_BASELINE_SAMPLES = 60
MIN_IMPACT_MINUTES = 2
MIN_OBSERVED_FRACTION = 0.8
MAX_SERVICES = 16
MAX_POINTS = 11_000
# error_rate is 5xx (and failed gRPC calls); client_error_rate is 4xx. A fault can surface as 4xx too
# (auth dependency down -> 401/403, lost route -> 404, overload -> 429), so it is judged against its own baseline.
# upstream_latency_p95: a proxy's own time on the upstream exchange (nginx $upstream_response_time). Never an
# impact signal; network_paths uses it to tell a stall inside the proxy from a slow path.
SIGNALS = ("request_rate", "error_rate", "client_error_rate", "latency_p95", "upstream_latency_p95")
# A proxy whose upstream time covers less than this share of its request-time peak spent the rest inside itself.
PROXY_INTERNAL_SHARE = 0.5
IMPACT_SIGNALS = ("error_rate", "client_error_rate", "latency_p95")
WORKLOAD_RATIO_LIMIT = 0.25
# A rise must be material: at least this multiple of the reference p95 and this absolute amount.
# Histogram quantiles are quantized, so a 1 ms step over the reference is not an impact.
MATERIAL_RATIO = 1.5
MATERIAL_FLOOR = {"error_rate": 10 / 60, "client_error_rate": 10 / 60, "latency_p95": 0.02}   # errors/second, seconds
_FIELDS = {"schema", "source_provenance", "support_start", "analysis_start", "analysis_end", "services"}


def load(capture: dict) -> dict:
    """Validate one evidence document and return {service: {signal: Series indexed by minute end}}."""
    if not isinstance(capture, dict) or capture.get("schema") != SCHEMA or set(capture) != _FIELDS:
        raise ValueError("HTTP evidence must match the supported schema")
    provenance = capture["source_provenance"]
    if not isinstance(provenance, str) or not provenance.strip():
        raise ValueError("HTTP evidence source provenance is required")
    start, analysis_start, end = (capture[k] for k in ("support_start", "analysis_start", "analysis_end"))
    if any(type(v) is not int or v % MINUTE for v in (start, analysis_start, end)) or not start <= analysis_start < end:
        raise ValueError("HTTP evidence needs ordered minute-aligned bounds")
    services = capture["services"]
    if not isinstance(services, dict) or not 1 <= len(services) <= MAX_SERVICES:
        raise ValueError("HTTP evidence must name between one and 16 services")
    parsed = {}
    for name, signals in services.items():
        if not isinstance(name, str) or not name.strip() or not isinstance(signals, dict) or not set(signals) <= set(SIGNALS):
            raise ValueError("HTTP evidence service or signal names are invalid")
        parsed[name] = {}
        for signal, points in signals.items():
            if not isinstance(points, list) or len(points) > MAX_POINTS:
                raise ValueError("HTTP evidence series must be bounded lists")
            ticks, values = [], []
            for point in points:
                if (not isinstance(point, list) or len(point) != 2 or type(point[0]) is not int
                        or point[0] % MINUTE or not start < point[0] <= end
                        or isinstance(point[1], bool) or not isinstance(point[1], (int, float))
                        or not math.isfinite(point[1]) or point[1] < 0):
                    raise ValueError("HTTP evidence points must be minute-aligned finite non-negative numbers")
                ticks.append(point[0]); values.append(float(point[1]))
            if len(set(ticks)) != len(ticks):
                raise ValueError("HTTP evidence series contain a duplicate minute")
            parsed[name][signal] = pd.Series(values, index=ticks, dtype=float).sort_index()
    return {"provenance": provenance, "start": analysis_start, "end": end, "series": parsed}


def _runs(minutes: list[int]) -> list[tuple[int, int]]:
    runs = []
    for tick in sorted(minutes):
        if runs and tick == runs[-1][1] + MINUTE:
            runs[-1] = (runs[-1][0], tick)
        else:
            runs.append((tick, tick))
    return runs


def unhealthy_baseline_minutes(baselines: Sequence[dict], error_floor: float | None = None) -> list[int]:
    """Baseline minutes in which any entry point served errors above the material floor.

    A lookback baseline can overlap an incident or an earlier experiment. Its errors would raise the
    reference and hide the same failure in the observation (seen 2026-11-25: baseline error p95 0.65/s).
    """
    floor = MATERIAL_FLOOR["error_rate"] if error_floor is None else error_floor
    return sorted({int(t) for b in baselines for signals in b["series"].values()
                   for t, v in signals.get("error_rate", pd.Series(dtype=float)).items() if v > floor})


# A service needs a few minutes to settle after a fault stops (the Pack C ladder waits 5).
EXPERIMENT_RECOVERY = 5 * MINUTE


def experiment_minutes(experiments: Sequence[dict], start: int, end: int) -> set[int]:
    """Minute ends in (start, end] from an experiment's start until EXPERIMENT_RECOVERY after it stopped."""
    minutes: set[int] = set()
    for run in experiments:
        first = max(run["start"] // MINUTE * MINUTE + MINUTE, start + MINUTE)
        last = min(-(-(run["end"] + EXPERIMENT_RECOVERY) // MINUTE) * MINUTE, end)
        minutes.update(range(first, last + 1, MINUTE))
    return minutes


def screen_experiments(experiments: Sequence[dict], spans: Sequence[tuple[int, int]]) -> tuple[set[int], list[dict]]:
    """Baseline minutes our own audited experiments touched, and those runs.

    A lookback baseline can hold an earlier fault that caused no 5xx (a CPU step before a ladder's next step);
    it would raise the reference and hide the same fault in the observation.
    """
    minutes: set[int] = set()
    runs = []
    for run in experiments:
        touched = set().union(*(experiment_minutes([run], a, b) for a, b in spans))
        if touched:
            minutes |= touched
            runs.append({k: run[k] for k in ("run_id", "start", "end", "closed")})
    return minutes, runs


def evaluate(observation: dict, baselines: Sequence[dict], error_floor: float | None = None,
             experiments: Sequence[dict] = (), slo: dict[str, float] | None = None) -> dict:
    """Return impact windows and a workload comparison. Statuses never imply a verdict.

    error_floor overrides the errors/second floor (5xx and 4xx) for a low-traffic system profile.
    slo holds fixed limits per impact signal (seconds, errors/second). A signal above its SLO is impact even where the
    baseline was as bad, and it is judged even without a baseline; baseline minutes over the SLO are reported, since
    they mean the "normal" the relative limit compares against was itself failing.
    Only 5xx minutes screen the baseline: steady 4xx (bots, stale links) is ordinary traffic, not an incident.
    """
    floors = MATERIAL_FLOOR if error_floor is None else {**MATERIAL_FLOOR, "error_rate": error_floor,
                                                         "client_error_rate": error_floor}
    start, end = observation["start"], observation["end"]
    if any(b["provenance"] != observation["provenance"] or b["end"] > start for b in baselines):
        raise ValueError("HTTP baseline must share the source and end before the observation begins")
    window = range(start + MINUTE, end + 1, MINUTE)
    screened = unhealthy_baseline_minutes(baselines, floors["error_rate"])
    from_runs, runs = screen_experiments(experiments, [(b["start"], b["end"]) for b in baselines])
    excluded = sorted(set(screened) | from_runs)
    slo = slo or {}
    windows, evaluated, sparse, baseline_over_slo = [], [], [], []
    for service, signals in sorted(observation["series"].items()):
        for signal in IMPACT_SIGNALS:
            if signal not in signals:
                continue
            # A unit that was down for the whole baseline has no series there: that is no baseline, not an error.
            parts = [b["series"][service][signal] for b in baselines if signal in b["series"].get(service, {})]
            past = pd.concat(parts) if parts else pd.Series(dtype=float)
            past = past.drop(index=excluded, errors="ignore")
            fixed = slo.get(signal)
            if fixed is not None and len(past):
                over = int((past > fixed).sum())
                if over:
                    baseline_over_slo.append({"service": service, "signal": signal, "minutes": over, "of": len(past),
                                              "slo": fixed})
            if len(past) < MIN_BASELINE_SAMPLES and fixed is None:
                continue
            high = float(past.quantile(.95)) if len(past) >= MIN_BASELINE_SAMPLES else None
            current = signals[signal].reindex(window)
            # A silent or mostly missing window is unknown, never "no impact".
            if current.notna().sum() < MIN_OBSERVED_FRACTION * len(window):
                sparse.append(f"{service}:{signal}")
                continue
            relative = None if high is None else max(high * MATERIAL_RATIO, high + floors[signal])
            limit = min(x for x in (relative, fixed) if x is not None)
            source = "slo" if relative is None or (fixed is not None and fixed < relative) else "baseline"
            outside = [int(t) for t, v in current.items() if pd.notna(v) and v > limit]
            evaluated.append(f"{service}:{signal}")
            for first, last in _runs(outside):
                minutes = (last - first) // MINUTE + 1
                if minutes >= MIN_IMPACT_MINUTES:
                    windows.append({"service": service, "signal": signal, "first_minute_end": first,
                                    "last_minute_end": last, "minutes": minutes,
                                    "peak": float(current.loc[first:last].max()), "baseline_p95": high,
                                    "material_limit": limit, "limit_source": source})
    if evaluated:
        status = "evaluated"
    else:
        status = "no_observations" if sparse else "no_baseline"
    screen = {"rule": "entry_error_rate_above_floor", "error_floor": floors["error_rate"],
              "excluded_minutes": len(screened),
              "excluded_runs": [{"first_minute_end": a, "last_minute_end": b} for a, b in _runs(screened)][:20],
              "experiment_minutes": len(from_runs), "experiment_runs": runs[:20]}
    return {"status": status, "evaluated_signals": evaluated, "unobserved_signals": sparse,
            "windows": windows, "workload": _workload(observation, baselines, window, excluded),
            "baseline_screen": screen, "slo": slo, "baseline_over_slo": baseline_over_slo}


def mean_rate(series: pd.Series) -> float:
    """Requests/second over a span: the mean of its per-minute rates, i.e. its total divided by its length.

    Not the median: at a few requests per minute a 1m rate() over 15 s scrapes is quantized (2 rpm reads
    only 1/45 or 2/45 per second), so the median lands on either step while the mean stays at the true rate.
    """
    return float(series.mean())


def _workload(observation: dict, baselines: Sequence[dict], window: range, excluded: Sequence[int] = ()) -> dict:
    rows = {}
    for service, signals in sorted(observation["series"].items()):
        past = [b["series"][service]["request_rate"].drop(index=excluded, errors="ignore")
                for b in baselines if "request_rate" in b["series"].get(service, {})]
        now = signals.get("request_rate", pd.Series(dtype=float)).reindex(window).dropna()
        if not past or len(pd.concat(past)) < MIN_BASELINE_SAMPLES or now.empty:
            continue
        before, current = mean_rate(pd.concat(past)), mean_rate(now)
        ratio = current / before if before > 0 else None
        rows[service] = {"baseline_mean": before, "observed_mean": current, "ratio": ratio,
                         "status": "comparable" if ratio is not None and abs(ratio - 1) <= WORKLOAD_RATIO_LIMIT else "different"}
    if not rows:
        return {"status": "unknown", "services": {}}
    return {"status": "comparable" if all(r["status"] == "comparable" for r in rows.values()) else "different",
            "services": rows}


def network_paths(observation: dict, impact: dict, paths: Sequence[tuple[str, str]],
                  eligible: Sequence[tuple[str, list[dict]]] = ()) -> list[dict]:
    """Split each caller latency impact window between the upstream it forwards to and the path to it.

    A proxy's request time holds the upstream's own server time plus both hosts' network stacks and the link.
    If the upstream's latency stays inside its limit while the caller's does not, the extra time is on that path.
    eligible: (unit, corroborating impact windows) of eligible units; one that shares the window may explain it.
    When the caller also reports its upstream time (nginx $upstream_response_time) and that stays well under its
    request time, the extra time was spent inside the caller, not on the path: proxy_internal.
    """
    findings = []
    for caller, callee in paths:
        for w in impact["windows"]:
            if (w["service"], w["signal"]) != (caller, "latency_p95"):
                continue
            first, last = w["first_minute_end"], w["last_minute_end"]
            slow = any(v["service"] == callee and v["signal"] == "latency_p95" and v["first_minute_end"] <= last + MINUTE
                       and v["last_minute_end"] >= first - MINUTE for v in impact["windows"])
            units = sorted(unit for unit, windows in eligible if w in windows)
            if slow:
                status = "callee_slow"
            elif f"{callee}:latency_p95" not in impact["evaluated_signals"]:
                status = "callee_unknown"
            else:
                status = "unit_candidate" if units else "path_suspected"
            during = observation["series"].get(callee, {}).get("latency_p95", pd.Series(dtype=float)).loc[first:last]
            upstream = observation["series"].get(caller, {}).get("upstream_latency_p95", pd.Series(dtype=float)).loc[first:last]
            upstream_peak = float(upstream.max()) if upstream.notna().any() else None
            if (status in ("path_suspected", "unit_candidate") and upstream_peak is not None
                    and upstream_peak < PROXY_INTERNAL_SHARE * w["peak"]):
                status = "proxy_internal"
            findings.append({"caller": caller, "callee": callee, "status": status, "first_minute_end": first,
                             "last_minute_end": last, "caller_peak": w["peak"],
                             "callee_peak": float(during.max()) if during.notna().any() else None,
                             "caller_upstream_peak": upstream_peak, "units": units})
    return findings
