"""Explicit local-only per-service baseline; never an inference fallback."""
from __future__ import annotations

import copy
from dataclasses import dataclass
import math

import numpy as np

from chaosgen.evaluation import adaptive_benchmark as b
from chaosgen.evaluation import eadro_followup as f

PROTOCOL_SHA256 = "8c6cbb69dd165e92acf0a795a9a396bc5bb75d8e01a8c4f7a692e8e786936584"


@dataclass
class ServiceBaseline:
    models: dict
    local_scope: str
    support: dict

    def scores(self, values, *, service, local_scope):
        if local_scope != self.local_scope:
            raise ValueError("UNSUPPORTED_PROFILE: different local domain")
        if service not in self.models:
            raise ValueError("UNSUPPORTED_SERVICE: no fitting history; no pooled fallback")
        return self.models[service].scores(values, local_scope=local_scope)


def fit_services(fitting, calibration, profile, recipe):
    if profile.lane != "local_only_unknown" or not profile.local_scope:
        raise ValueError("Native local-only profile required")
    if not fitting or set(fitting) != set(calibration) or len(fitting) > 40:
        raise ValueError("UNAVAILABLE: matching service fit/calibration inventories required")
    # Validate every service before any fitting, rather than partially learning.
    for service in fitting:
        for purpose, minimum, values in (("fit", recipe.minimum_fit_rows, fitting[service]),
                                        ("calibration", recipe.minimum_calibration_rows, calibration[service])):
            if (values.ndim != 2 or values.shape[1] != len(profile.columns)
                    or not np.isfinite(values).all() or len(values) < minimum):
                raise ValueError(f"UNAVAILABLE: insufficient finite {purpose} support for {service}")
    models, support = {}, {}
    for service in sorted(fitting):
        matrix = fitting[service]
        model = b.fit_detector("median_iqr", matrix, profile, recipe)
        q25, q75 = np.quantile(matrix, [0.25, 0.75], axis=0)
        support[service] = {"fit_rows": len(matrix), "calibration_rows": len(calibration[service]),
            "zero_iqr_features": int(((q75 - q25) == 0).sum()),
            "floor_applied_features": int((model.denominator > q75 - q25).sum()),
            "model_id": model.identifier, "center": model.center.tolist(),
            "denominator": model.denominator.tolist()}
        models[service] = model
    return ServiceBaseline(models, profile.local_scope, support)


def _healthy_matrices(acquisitions, profile, purpose):
    groups = {}
    for acq in sorted(acquisitions, key=lambda a: a.key):
        for part in acq.portions:
            if part.purpose != purpose:
                continue
            frame, quality = b._part_rows(acq, part, profile)
            values = frame.to_numpy(dtype=float)
            valid = np.isfinite(values).all(axis=1) & quality.status.eq("SCOREABLE").to_numpy()
            services = np.array([f.service_name(e) for e in frame.index.get_level_values("entity")])
            for service in sorted(set(services)):
                groups.setdefault(service, []).append(values[valid & (services == service)])
    return {service: np.concatenate(parts) for service, parts in groups.items()}


def score_portion(acq, part, profile, baseline):
    if baseline.local_scope != profile.local_scope:
        raise ValueError("UNSUPPORTED_PROFILE: local scoring domain mismatch")
    frame, quality = b._part_rows(acq, part, profile)
    values = frame.to_numpy(dtype=float)
    services = np.array([f.service_name(e) for e in frame.index.get_level_values("entity")])
    if set(services) - baseline.models.keys():
        raise ValueError("UNSUPPORTED_SERVICE: evaluation inventory changed; no pooled fallback")
    valid = np.isfinite(values).all(axis=1) & quality.status.eq("SCOREABLE").to_numpy()
    scores = np.full(len(frame), np.nan)
    for service in sorted(baseline.models):
        selected = valid & (services == service)
        if selected.any():
            scores[selected] = baseline.scores(values[selected], service=service, local_scope=profile.local_scope)
    return [{"entity": entity, "bin_start": timestamp.timestamp(),
             "score": float(score) if math.isfinite(score) else None}
            for (timestamp, entity), score in zip(frame.index, scores, strict=True)]


def run_per_service(acquisitions, profile, recipe, manifest, original, followup):
    b._validate(acquisitions, profile, recipe)
    if (profile.lane != "local_only_unknown" or original["local_scope"] != profile.local_scope
            or followup["protocol_sha256"] != f.PROTOCOL_SHA256 or len(followup["results"]) != 8):
        raise ValueError("Approved local native inputs and prior frozen follow-up required")
    fitting = _healthy_matrices(acquisitions, profile, "target_fit")
    calibration = _healthy_matrices(acquisitions, profile, "target_calibration")
    baseline = fit_services(fitting, calibration, profile, recipe)
    calibration_scores = np.concatenate([baseline.scores(calibration[s], service=s,
        local_scope=profile.local_scope) for s in sorted(calibration)])
    labels = {}
    for declaration in manifest["inputs"]:
        for number, fault in enumerate(declaration["labels"]["faults"], 1):
            labels[declaration["acquisition"] + f"/fault-{number}"] = (
                declaration["exact_container_service_aliases"][fault["name"]], fault["start"])
    # Preserve the original observation-completeness gates, independently of scores.
    reference = next(r for r in original["results"] if r["experiment"] == "C"
                     and r["detector"] == "median_iqr" and r["status"] == "COMPLETE")
    reference_parts = {(run["acquisition"], p["purpose"], p["window"]["start"]): p
                       for run in reference["runs"] for p in run["portions"]}
    scored = []
    for acq in sorted(acquisitions, key=lambda a: a.key):
        for part in acq.portions:
            if part.purpose in {"fault", "healthy"}:
                scored.append((acq, part, score_portion(acq, part, profile, baseline)))
    records = []
    for target in f.TARGETS:
        threshold = f.cutoff(calibration_scores, target)
        healthy, faults = None, []
        for acq, part, scored_rows in scored:
            rows = [{**r, "exceeds": r["score"] > threshold["value"] if r["score"] is not None else None}
                    for r in scored_rows]
            if part.purpose == "healthy":
                if healthy is not None:
                    raise ValueError("Exactly one healthy evaluation recording required")
                metrics = b.measure_bins(rows)
                incidents = f.group_incidents(metrics["events"])
                hours = (max(r["bin_start"] for r in rows) + 60 - min(r["bin_start"] for r in rows)) / 3600
                healthy = {**f._summary(metrics), "incidents": incidents, "incident_count": len(incidents),
                    "wall_clock_hours": hours, "incidents_per_wall_clock_hour": len(incidents) / hours,
                    "coincidence": f.coincidence(rows, followup["sample_plan"])}
            else:
                service, onset = labels[part.episode]
                if onset != part.onset:
                    raise ValueError("Exact label onset mismatch")
                kwargs = {"episode": part.episode, "onset": onset, "end": part.followup_end}
                any_metrics = b.measure_bins(rows, **kwargs)
                matched = b.measure_bins(f.matching_rows(rows, service), **kwargs)
                reference_part = reference_parts[(acq.key, part.purpose, part.window.start)]
                for seconds, window in reference_part["metrics"]["windows"].items():
                    if window["status"] != "AVAILABLE":
                        any_metrics["windows"][seconds] = dict(window)
                        matched["windows"][seconds] = dict(window)
                faults.append({"episode": part.episode, "injected_service": service,
                    "prior_fault_dependency_overlap": part.prior_fault_dependency_overlap,
                    "any_service": f._summary(any_metrics), "injected_service_only": f._summary(matched)})
        if healthy is None:
            raise ValueError("Untouched healthy evaluation required")
        records.append({"detector": "per_service_median_iqr", "calibration_target": target,
            "threshold": threshold, "normalization": "per-service healthy fit; one pooled calibration cutoff",
            "any_service_recall_300": f._recall(faults, "any_service"),
            "injected_service_recall_300": f._recall(faults, "injected_service_only"),
            "healthy": healthy, "faults": faults})
    return {"schema": "eadro-per-service-comparison/1", "protocol_sha256": PROTOCOL_SHA256,
        "reference_followup_protocol_sha256": f.PROTOCOL_SHA256, "lane": profile.lane,
        "local_scope": profile.local_scope, "per_service_support": baseline.support,
        "sample_plan": copy.deepcopy(followup["sample_plan"]),
        "reference_points_unchanged": True, "results": copy.deepcopy(followup["results"]) + records,
        "unavailable": copy.deepcopy(followup["unavailable"]),
        "limitations": followup["limitations"] + [
            "Per-service centers/IQRs; pooled cutoff retained to isolate normalization",
            "30 overlapping fitting rows per service are an execution sample, not independent trials",
            "No cutoff or confirmation length selected from Eadro"]}
