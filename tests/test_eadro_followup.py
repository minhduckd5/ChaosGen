"""Fabricated follow-up measurements; no public payload or saved model reads."""
import copy
from dataclasses import replace
import json

import numpy as np
import pytest

from chaosgen.evaluation import adaptive_benchmark as b
from chaosgen.evaluation import eadro_followup as f
from chaosgen.evaluation.corpus_contract import Window
from tests.test_local_numeric_benchmark import native_inputs, native_acquisition, local_profile


def entity(name):
    return json.dumps({"cluster": "fabricated-run", "namespace": "eadro-dataset", "kind": "service", "name": name})


def rows(*, gap=False):
    return [{"entity": entity(s), "bin_start": t, "exceeds": None if gap and t == 120 else s == "other"}
            for t in range(0, 600, 60) for s in ("injected", "other")]


def plan(onsets=(18.5,)):
    return {"observed_start": 0, "observed_end": 600,
            "samples": [{"onset_seconds": t, "assigned_service": "injected"} for t in onsets]}


@pytest.mark.parametrize("target", f.TARGETS)
def test_cutoffs_are_calibration_only_and_respect_budget_and_ties(target):
    scores = np.repeat(np.arange(100), 3)
    got = f.cutoff(scores, target)
    assert got["exceedances"] <= int(len(scores) * target)
    assert got["observed_exceedance"] <= target
    assert f.cutoff(np.ones(10), target)["exceedances"] == 0
    if target == 0.02:
        assert got["value"] == b.calibrate(scores)["value"]


def test_wrong_service_does_not_count_as_matched_detection():
    data = rows()
    args = {"episode": "f", "onset": 18.5, "end": 600}
    assert b.measure_bins(data, **args)["windows"]["300"]["detected"]
    assert not b.measure_bins(f.matching_rows(data, "injected"), **args)["windows"]["300"]["detected"]
    with pytest.raises(ValueError, match="exactly one"):
        f.matching_rows(data, "absent")
    collision = data + [{**data[0], "entity": data[0]["entity"].replace("fabricated-run", "different-run")}]
    with pytest.raises(ValueError, match="exactly one"):
        f.matching_rows(collision, "injected")


def test_incident_grouping_merges_simultaneous_services_but_not_adjacent_minutes():
    grouped = f.group_incidents([{"entity": entity(s), "confirmed_at": t}
                                for s, t in (("a", 120), ("b", 120), ("a", 180), ("b", 240))])
    assert [p["confirmed_at"] for p in grouped] == [120, 180, 240]
    assert len(grouped[0]["services"]) == 2


def test_random_windows_repeat_exactly_and_keep_five_minute_followup():
    a = f.sample_plan(0, 600, ["injected", "injected", "other"], count=100)
    assert a == f.sample_plan(0, 600, ["injected", "injected", "other"], count=100)
    assert all(0 <= s["onset_seconds"] <= 300 for s in a["samples"])
    assert a["samples_sha256"] == b.digest(a["samples"])
    with pytest.raises(ValueError):
        f.sample_plan(0, 300, ["injected"])


def test_coincidence_requires_valid_support_and_counts_the_assigned_service():
    got = f.coincidence(rows(), plan())
    assert got["any_service_rate"] == 1 and got["assigned_service_rate"] == 0
    assert got["eligible_windows"] == 1
    gap = f.coincidence(rows(gap=True), plan())
    assert gap["eligible_windows"] == 0 and gap["any_service_rate"] is None
    # A whole missing bin cannot be concealed by the remaining service's grid.
    missing = f.coincidence([r for r in rows() if r["bin_start"] != 120], plan())
    assert missing["unavailable_windows"] == 1


@pytest.mark.parametrize("onset", (0, 18.5, 60.001, 240.9))
def test_vectorized_random_window_rule_matches_exact_existing_kernel(onset):
    got = f.coincidence(rows(), plan((onset,)))
    ref = b.measure_bins(rows(), episode="pseudo", onset=onset, end=onset + 300)
    assert bool(got["any_service_hits"]) == ref["windows"]["300"]["detected"]


def test_local_followup_end_to_end_replays_two_percent_and_never_calibrates_fault_scores():
    fit, fault = native_inputs()
    fault.portions = (replace(fault.portions[0], episode="fault/fault-1"),)
    healthy = native_acquisition("healthy", 36000, 37800, [b.Portion("healthy", Window(36000, 37800), "fixture")])
    acquisitions = (fit, fault, healthy)
    profile, recipe = local_profile(), b.Recipe(mode="retrospective")
    declaration = {"inputs": [{"acquisition": a.scope["run"], "labels": {"faults":
        [{"name": "exact-container", "start": 18.5}] if a is fault else []},
        "exact_container_service_aliases": {"exact-container": "ts-auth-service"}} for a in acquisitions]}
    original = b.run_comparison(acquisitions, profile, recipe)
    got = f.run_followup(acquisitions, profile, recipe, declaration, original)
    assert got["original_two_percent_parity"] and len(got["results"]) == 8
    assert all(r["healthy"]["coincidence"]["eligible_windows"] == 5000 for r in got["results"])
    changed = copy.deepcopy(original)
    for rec in changed["results"]:
        for run in rec.get("runs", []):
            for part in run["portions"]:
                if part["purpose"] == "fault":
                    for row in part["rows"]:
                        if row["score"] is not None:
                            row.update(score=0.0, exceeds=False)
                    part["metrics"] = b.measure_bins(part["rows"], episode=part["metrics"]["episode"],
                        onset=part["exact_onset_seconds"], end=part["followup_censor_seconds"])
    again = f.run_followup(acquisitions, profile, recipe, declaration, changed)
    assert [r["threshold"] for r in got["results"]] == [r["threshold"] for r in again["results"]]
    assert all(r["injected_service_recall_300"]["detected"] == 0 for r in again["results"])
    with pytest.raises(ValueError, match="local lane"):
        f.run_followup(acquisitions, profile, recipe, declaration, {**original, "local_scope": "other"})
