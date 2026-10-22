"""Fabricated service baselines and local-only diagnostics; no public data."""
import copy
from dataclasses import replace

import numpy as np
import pytest

from chaosgen.evaluation import adaptive_benchmark as b
from chaosgen.evaluation import eadro_followup as f
from chaosgen.evaluation import per_service_baseline as s
from chaosgen.evaluation.corpus_contract import Window
from tests.test_local_numeric_benchmark import native_acquisition, native_inputs, local_profile


def test_service_normal_levels_are_separate_and_zero_floor_is_finite():
    profile, recipe = local_profile(), b.Recipe()
    width = len(profile.columns)
    fit = {"small": np.zeros((30, width)), "large": np.full((30, width), 1000.0)}
    cal = {name: value.copy() for name, value in fit.items()}
    model = s.fit_services(fit, cal, profile, recipe)
    assert model.scores(np.full((1, width), 1000), service="large", local_scope=profile.local_scope)[0] == 0
    assert model.scores(np.full((1, width), 1000), service="small", local_scope=profile.local_scope)[0] > 1000
    assert model.scores(np.zeros((1, width)), service="small", local_scope=profile.local_scope)[0] == 0
    assert all(p["zero_iqr_features"] == width for p in model.support.values())
    assert all(np.isfinite(p["denominator"]).all() for p in model.support.values())
    with pytest.raises(ValueError, match="UNSUPPORTED_SERVICE"):
        model.scores(np.zeros((1, width)), service="new", local_scope=profile.local_scope)
    with pytest.raises(ValueError, match="UNSUPPORTED_PROFILE"):
        model.scores(np.zeros((1, width)), service="small", local_scope="another-system")


@pytest.mark.parametrize("bad", ("short_fit", "short_calibration", "nan", "inventory"))
def test_all_service_support_validates_before_any_fit(bad, monkeypatch):
    profile, recipe = local_profile(), b.Recipe()
    fit = {name: np.zeros((30, len(profile.columns))) for name in ("a", "b")}
    cal = copy.deepcopy(fit)
    if bad == "short_fit": fit["b"] = fit["b"][:3]
    if bad == "short_calibration": cal["b"] = cal["b"][:3]
    if bad == "nan": fit["b"][0, 0] = np.nan
    if bad == "inventory": del cal["b"]
    monkeypatch.setattr(b, "fit_detector", lambda *a: pytest.fail("Fitted before all support validated"))
    with pytest.raises(ValueError, match="UNAVAILABLE"):
        s.fit_services(fit, cal, profile, recipe)


def test_calibration_changes_do_not_change_service_fitting_statistics():
    profile, recipe = local_profile(), b.Recipe()
    matrix = np.repeat(np.arange(30)[:, None], len(profile.columns), axis=1).astype(float)
    first = s.fit_services({"a": matrix}, {"a": matrix}, profile, recipe)
    second = s.fit_services({"a": matrix}, {"a": matrix + 10000}, profile, recipe)
    assert first.support == second.support
    assert f.cutoff(first.scores(matrix, service="a", local_scope=profile.local_scope), 0.02) != f.cutoff(
        second.scores(matrix + 10000, service="a", local_scope=profile.local_scope), 0.02)


def test_per_service_end_to_end_preserves_references_and_faults_cannot_change_fit_or_cutoffs():
    fit, fault = native_inputs()
    fault.portions = (replace(fault.portions[0], episode="fault/fault-1"),)
    healthy = native_acquisition("healthy", 36000, 37800, [b.Portion("healthy", Window(36000, 37800), "fixture")])
    acquisitions, profile, recipe = (fit, fault, healthy), local_profile(), b.Recipe(mode="retrospective")
    manifest = {"inputs": [{"acquisition": a.scope["run"], "labels": {"faults":
        [{"name": "exact-container", "start": 18.5}] if a is fault else []},
        "exact_container_service_aliases": {"exact-container": "ts-auth-service"}} for a in acquisitions]}
    original = b.run_comparison(acquisitions, profile, recipe)
    previous = f.run_followup(acquisitions, profile, recipe, manifest, original)
    frozen_previous = copy.deepcopy(previous)
    first = s.run_per_service(acquisitions, profile, recipe, manifest, original, previous)
    assert first["results"][:8] == previous["results"] and previous == frozen_previous
    assert first["sample_plan"] == previous["sample_plan"] and len(first["results"]) == 12
    assert all(r["healthy"]["coincidence"]["eligible_windows"] == 5000 for r in first["results"])
    # Only the fault acquisition changes; fit/calibration objects and windows stay fixed.
    fault.result.features.loc[:, profile.columns] *= 1000
    second = s.run_per_service(acquisitions, profile, recipe, manifest, original, previous)
    assert first["per_service_support"] == second["per_service_support"]
    assert [r["threshold"] for r in first["results"][8:]] == [r["threshold"] for r in second["results"][8:]]
    # UNKNOWN resets scoring support rather than imputation or statistical row rejection.
    fault.result.features.loc[:, profile.columns[0]] = np.nan
    rows = s.score_portion(fault, fault.portions[0], profile,
        s.fit_services(s._healthy_matrices(acquisitions, profile, "target_fit"),
                       s._healthy_matrices(acquisitions, profile, "target_calibration"), profile, recipe))
    assert rows and all(r["score"] is None for r in rows)
