"""Saved numeric pod-resource captures to the pinned three-detector scorer."""
from __future__ import annotations

import json
import hashlib
import math
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.metrics import silhouette_score
from threadpoolctl import threadpool_limits

from chaosgen.ml import frozen_pilot as pilot
from chaosgen.ml import lab_local_bundle as lab

SCHEMA = "lab-pod-resource-capture/1"
MAX_BYTES = 16 * 2**20
MAX_BINS = 1440
MAX_CAPTURE_BINS = MAX_BINS + 6
ROLES = {"resources", "resources_clock", "network", "network_clock"}
METRICS = (
    "container_cpu_system_seconds_total", "container_cpu_usage_seconds_total",
    "container_cpu_user_seconds_total", "container_memory_usage_bytes",
    "container_memory_working_set_bytes", "container_network_receive_bytes_total",
    "container_network_transmit_bytes_total",
)
LABELS = {"__name__", "source_metric", "namespace", "node", "pod", "uid", "id",
          "container", "interface", "cpu"}


def cluster_pooled_flags(values: list, rows: list, model, *, clustering_mode="fixed", n_clusters=2) -> dict:
    """Group raw pooled exceedances; the frozen detector itself is never fitted."""
    k = 2 if clustering_mode == "auto" else n_clusters
    fit_options = {"random_state": 42, "n_init": 10, "max_iter": 300, "algorithm": "lloyd"}
    config = {"n_clusters": k, **fit_options, "scaled_clip": 20, "minimum_rows": max(4, k)}
    result = {"label": f"Groups (k={k}, exploratory)", "status": "skipped", "reason": "Too few distinct flagged rows to cluster. Flags are shown below.",
              "flagged_rows": len(rows), "groups": [], "config": config}
    if len(rows) < config["minimum_rows"]:
        return result
    with np.errstate(over="raise", invalid="raise", divide="raise"):
        scaled = np.clip((np.asarray(values) - model.center) / model.denominator, -20, 20)
    if not np.isfinite(scaled).all():
        raise ValueError("Nonfinite clustering inputs")
    distinct = len(np.unique(scaled, axis=0))
    if distinct < k:
        return result
    with threadpool_limits(limits=1):
        fitted = KMeans(n_clusters=k, **fit_options).fit(scaled)
        if clustering_mode == "auto":
            sample = np.random.default_rng(42).choice(len(rows), min(len(rows), 512), replace=False)
            best_score = -math.inf
            for candidate in range(2, min(8, distinct, len(rows) - 1) + 1):
                trial = fitted if candidate == 2 else KMeans(n_clusters=candidate, **fit_options).fit(scaled)
                labels = trial.labels_[sample]
                if 1 < len(np.unique(labels)) < len(sample):
                    score = silhouette_score(scaled[sample], labels)
                    if score > best_score:
                        best_score = score
                        fitted = trial
    k = fitted.n_clusters
    config["n_clusters"] = k
    order = sorted(range(k), key=lambda index: tuple(fitted.cluster_centers_[index]))
    canonical = {original: index for index, original in enumerate(order)}
    for row, label in zip(rows, fitted.labels_, strict=True):
        row["cluster_id"] = canonical[int(label)]
    groups = [{"cluster_id": index, "rows": sum(row["cluster_id"] == index for row in rows),
               "services": sorted({row["service"] for row in rows if row["cluster_id"] == index})}
              for index in range(k)]
    return {**result, "label": f"Groups (k={k}, exploratory)", "status": "clustered",
            "reason": "Grouped pooled raw threshold exceedances.", "groups": groups}


def read_capture(path: Path) -> dict:
    with Path(path).open("rb") as stream:
        payload = stream.read(MAX_BYTES + 1)
    if len(payload) > MAX_BYTES:
        raise ValueError("Resource capture exceeds the 16 MiB limit")
    capture = json.loads(payload)
    if not isinstance(capture, dict) or capture.get("schema") != SCHEMA:
        raise ValueError("A saved pod-resource numeric capture is required")
    required = {"schema", "bindings", "source_provenance", "support_start",
                "analysis_start", "analysis_end", "items"}
    if set(capture) != required:
        raise ValueError("Resource capture fields differ from the supported schema")
    return capture


def capture_matrices(capture: dict) -> dict:
    """Join bounded numeric matrices; duplicate support is rejected, never averaged."""
    start, analysis, end = (capture[key] for key in ("support_start", "analysis_start", "analysis_end"))
    if (any(type(t) is not int or t % 60 for t in (start, analysis, end))
            or start < 0 or analysis - start < 360 or analysis >= end
            or end - analysis > MAX_BINS * 60 or end - start > MAX_CAPTURE_BINS * 60):
        raise ValueError("A bounded UTC minute grid with six support minutes is required")
    items = capture["items"]
    if not isinstance(items, list) or not 1 <= len(items) <= 64:
        raise ValueError("Resource capture has an invalid matrix count")
    data = {role: {} for role in ROLES}
    pods = {binding["pod"]: binding for binding in capture["bindings"].values()}
    seen = set()
    series_count = 0
    for item in items:
        role = item["role"]
        if role not in ROLES:
            raise ValueError("Only pod-resource metrics and sample clocks are supported")
        seen.add(role)
        body = item["response"]
        if (body.get("status") != "success" or body.get("warnings") or body.get("infos")
                or body["data"]["resultType"] != "matrix"):
            raise ValueError("Complete numeric matrix responses are required")
        series = body["data"]["result"]
        if not isinstance(series, list):
            raise ValueError("Numeric matrix series must be a list")
        series_count += len(series)
        if series_count > 512:
            raise ValueError("Resource capture exceeds the series limit")
        for row in series:
            labels = row["metric"]
            if (not isinstance(labels, dict) or set(labels) - LABELS
                    or any(not isinstance(v, str) or len(v) > 512 for v in labels.values())):
                raise ValueError("Only bounded pod-resource identity labels are accepted")
            metric = labels.get("source_metric")
            if metric not in METRICS or metric.startswith("container_network") != role.startswith("network"):
                raise ValueError("Resource metric differs from its declared role")
            binding = pods.get(labels.get("pod"))
            if binding is not None and (
                labels.get("namespace") != binding["namespace"] or labels.get("node") != binding["node"]
                or (role.startswith("resources") and labels.get("id") != binding["pod_cgroup_id"])
                or ("uid" in labels and labels["uid"] != binding["uid"])
            ):
                raise pilot.FrozenAdmissionError(
                    "No eligible detector: identity drift. Telemetry identity differs "
                    "from the capture binding. Analysis stopped."
                )
            key = json.dumps(labels, sort_keys=True)
            target = data[role].setdefault(key, {"metric": labels, "values": {}})
            values = row["values"]
            if not isinstance(values, list) or len(values) > MAX_CAPTURE_BINS + 1:
                raise ValueError("Resource series exceeds its sample limit")
            for tick, value in values:
                if (type(tick) not in (int, float) or not math.isfinite(tick)
                        or tick % 60 or not start <= tick <= end):
                    raise ValueError("Resource sample lies outside the declared minute grid")
                if tick in target["values"]:
                    raise ValueError("Duplicate numeric support")
                if not isinstance(value, (str, int, float)) or isinstance(value, bool):
                    raise ValueError("Numeric aggregate values are required")
                try:
                    target["values"][tick] = float(value)
                except ValueError:
                    raise ValueError("Numeric aggregate values are required") from None
    if seen != ROLES:
        raise ValueError("Both resource and network sample-clock roles are required")
    return data


def physical_channels(data: dict, binding: dict, start: int, end: int) -> pd.DataFrame:
    """Mirror the pinned Gate C endpoint arithmetic without editing that scorer.

    Parity tests cover this adapter against scripts/score_frozen_gate_c.py:physical.
    Counter differences use source elapsed time; gauge values use the endpoint.
    """
    columns = []
    for metric in METRICS:
        role = "network" if metric.startswith("container_network") else "resources"
        matches = [(key, row) for key, row in data[role].items()
                   if row["metric"].get("pod") == binding["pod"]
                   and row["metric"].get("namespace") == binding["namespace"]
                   and row["metric"].get("node") == binding["node"]
                   and row["metric"].get("source_metric") == metric
                   and (role == "network" or row["metric"].get("id") == binding["pod_cgroup_id"])]
        values = []
        for tick in range(start + 60, end + 1, 60):
            value = np.nan
            if len(matches) == 1:
                key, row = matches[0]
                clocks = data[role + "_clock"].get(key, {}).get("values", {})
                try:
                    now, old = row["values"][tick], row["values"][tick - 60]
                    nc, oc = clocks[tick], clocks[tick - 60]
                    if (all(math.isfinite(v) and v >= 0 for v in (now, old, nc, oc))
                            and 0 <= tick - nc <= 90 and 0 <= tick - 60 - oc <= 90):
                        if metric.endswith("_total"):
                            if now >= old and nc > oc:
                                value = (now - old) / (nc - oc)
                        else:
                            value = now
                except KeyError:
                    pass
            values.append(value)
        columns.append(values)
    return pd.DataFrame(np.array(columns).T, columns=lab.CHANNELS,
                        index=pd.to_datetime(list(range(start, end, 60)), unit="s", utc=True))


def analyze_saved_capture(path: Path, *, root: Path = pilot.PROJECT_ROOT):
    return analyze_capture_data(read_capture(path), root=root)


def analyze_capture_data(capture: dict, *, root: Path = pilot.PROJECT_ROOT, clustering_mode="fixed", n_clusters=2):
    """Use only the owned bundle; capture bytes never nominate an artifact to load."""
    return _analyze_capture(capture, lambda: pilot.admit_frozen_pilot(
        capture["bindings"], source_provenance=capture["source_provenance"], root=root),
        clustering_mode=clustering_mode, n_clusters=n_clusters)


def analyze_inventory_capture(capture: dict, *, directory: Path, manifest_sha256: str):
    """Review a locally selected and pinned candidate without changing live admission."""
    def admit():
        bundle = lab.load(directory, manifest_sha256=manifest_sha256)
        if (bundle["schema"] != "lab-local-bundle/2"
                or bundle["bindings"] != capture["bindings"]
                or bundle["evidence"]["source_provenance"] != capture["source_provenance"]):
            raise pilot.FrozenAdmissionError("Candidate inventory or source differs from the capture")
        return {"bundle": bundle, "approval_sha256": None, "approval": {
            "bundle": directory.name, "manifest_sha256": manifest_sha256, "owner_approval": {
                "limits": "Saved-capture review only. Detection quality has not been evaluated.",
                "selection_status": "Pooled median/IQR is the provisional grouping reference.",
            },
        }}

    return _analyze_capture(capture, admit, clustering_mode="fixed", n_clusters=2)


def _analyze_capture(capture, admit, *, clustering_mode, n_clusters):
    from chaosgen.gui.analysis_pipeline import AnalysisResult

    try:
        data = capture_matrices(capture)
        admitted = admit()
        bundle = admitted["bundle"]
        approval = admitted["approval"]
        scores = []
        flagged_features = []
        flagged_rows = []
        advisor_evidence = {}
        primary_model = bundle["models"]["pooled_median_iqr"]
        threshold = float(bundle["thresholds"]["pooled_median_iqr"]["value"])
        counts = {name: 0 for name in sorted(pilot.DETECTORS)}
        unknown = 0
        feature_hash = hashlib.sha256()
        services = lab.SERVICES if bundle["schema"] == "lab-local-bundle/1" else sorted(bundle["bindings"])
        for service in services:
            binding = capture["bindings"][service]
            raw = physical_channels(data, binding, capture["support_start"], capture["analysis_end"])
            frame = lab.features(raw).loc[:, list(lab.COLUMNS)]
            frame = frame.loc[frame.index >= pd.to_datetime(capture["analysis_start"], unit="s", utc=True)]
            feature_hash.update(service.encode())
            feature_hash.update(frame.to_numpy(dtype="<f8").tobytes())
            scored = lab.score(bundle, frame, service=service, binding=binding)
            flagged = scored.loc[scored["pooled_median_iqr__alarm"]]
            flagged_features.extend(frame.loc[flagged.index].to_numpy())
            if not flagged.empty:
                peak = flagged["pooled_median_iqr"].idxmax()
                row = frame.loc[peak].to_numpy()
                deviations = (row - primary_model.center) / primary_model.denominator
                ordered = sorted(
                    (i for i, value in enumerate(deviations) if math.isfinite(value)),
                    key=lambda i: -abs(deviations[i]),
                )
                advisor_evidence[service] = {
                    "namespace": binding["namespace"],
                    "threshold": threshold,
                    "peak_features": {
                        f"feature_{j}": {"metric": lab.COLUMNS[i], "value": float(row[i]),
                                         "robust_scaled_deviation": float(deviations[i]),
                                         "timestamp": int(peak.timestamp())}
                        for j, i in enumerate(ordered[:3], 1)
                    },
                }
            for timestamp, row in scored.iterrows():
                scoreable = row["status"] == "SCOREABLE"
                unknown += not scoreable
                detector_rows = {}
                for name in counts:
                    value = float(row[name]) if scoreable else None
                    if scoreable and not math.isfinite(value):
                        raise ValueError("Frozen detector returned a nonfinite score")
                    flag = bool(row[name + "__alarm"]) if scoreable else None
                    counts[name] += flag is True
                    detector_rows[name] = {"score": value, "flagged": flag}
                item = {"service": service, "bin_start": int(timestamp.timestamp()),
                        "status": row["status"], "detectors": detector_rows, "cluster_id": None}
                scores.append(item)
                if detector_rows["pooled_median_iqr"]["flagged"] is True:
                    flagged_rows.append(item)
        clustering = cluster_pooled_flags(flagged_features, flagged_rows, bundle["models"]["pooled_median_iqr"],
                                          clustering_mode=clustering_mode, n_clusters=n_clusters)
        flag_sets = {name: {i for i, row in enumerate(scores) if row["detectors"][name]["flagged"] is True}
                     for name in counts}
        agreement = [{"detector": name, "flagged": counts[name],
                      "overlap": {other: len(flag_sets[name] & flag_sets[other]) for other in counts}}
                     for name in counts]
        details = {"stage": "review", "primary_detector": "pooled_median_iqr",
            "bundle": approval["bundle"], "approval_sha256": admitted["approval_sha256"],
            "manifest_sha256": approval["manifest_sha256"],
            "reference_reason": ("OWNER_PILOT_REFERENCE" if bundle["schema"] == "lab-local-bundle/1"
                                 else "PROVISIONAL_CANDIDATE_REFERENCE"),
            "switching_status": "NOT_ENABLED",
            "feature_columns": list(lab.COLUMNS), "flag_counts": counts,
            "feature_sha256": feature_hash.hexdigest(),
            "unknown_rows": int(unknown), "scoreable_rows": len(scores) - int(unknown),
            "scores": scores, "clustering_status": clustering["status"], "clustering": clustering,
            "agreement": agreement,
            "flagged_row_definition": "One scoreable service-minute row with pooled score strictly greater than its frozen threshold; before confirmation, grouping or deduplication.",
            "limits": admitted["approval"]["owner_approval"].get("limits", "Synthetic fixture only"),
            "selection_status": admitted["approval"]["owner_approval"].get("selection_status", "Synthetic fixture only"),
            "coverage_ratio": (len(scores) - int(unknown)) / len(scores) if scores else 0}
        return AnalysisResult(source_label="pod-resource telemetry window",
            metric_series=sum(len(data[role]) for role in ("resources", "network")),
            total_samples=sum(len(row["values"]) for role in ("resources", "network")
                              for row in data[role].values()),
            log_streams=0, feature_rows=len(scores),
            lookback_hours=(capture["analysis_end"] - capture["analysis_start"]) / 3600,
            window_start=datetime.fromtimestamp(capture["analysis_start"], timezone.utc),
            window_end=datetime.fromtimestamp(capture["analysis_end"], timezone.utc),
            clustering_label=clustering["reason"],
            model_effective=approval["bundle"], candidate_details=details,
            frozen_advisor_evidence=advisor_evidence)
    except (KeyError, TypeError, AttributeError, OverflowError, RecursionError) as exc:
        raise ValueError("Invalid saved resource capture structure") from exc
