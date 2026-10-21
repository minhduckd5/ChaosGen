"""Fabricated numeric telemetry only; estimator operations are offline benchmarks."""

from dataclasses import replace
import hashlib
import json

import numpy as np
import pandas as pd
import pytest

from chaosgen.evaluation import adaptive_benchmark as b
from chaosgen.evaluation.corpus_contract import Window
from chaosgen.evaluation.public_metric_adapters import Entity, MetricRule, NumericSeries, Scope, assemble
from scripts.run_adaptive_benchmark import execute, load_declaration, main

PROFILE = b.Profile("resource-memory/fixture", ("memory__mean",), (1.0,))


def part(purpose, start, end, episode=None):
    return b.Portion(purpose, Window(start, end), "fabricated healthy/episode witness", episode)


def acquisition(application, run, portions, start=0, end=10020, spike=1000):
    source = "rcaeval" if application in {"online_boutique", "train_ticket", "sock_shop"} else (
        "eadro" if application == "social_network" else "open5gs")
    scope = Scope(source, application, run, start, end)
    points = [(t, spike if any(p.purpose == "fault" and p.window.start <= t < p.window.end
                               for p in portions) else 100 + np.sin(t / 600)) for t in range(start, end, 60)]
    result = assemble(scope, [NumericSeries(Entity("fixture", "service", "cart"),
        MetricRule("memory", "bytes", "gauge", 60, "fixture unit witness", "working-set memory"), points, "mem")])
    role = "source_train" if application == "online_boutique" else (
        "development" if application == "sock_shop" else "final_target")
    pin = hashlib.sha256(json.dumps(points).encode() + run.encode()).hexdigest()
    faults = sorted([p.window for p in portions if p.purpose == "fault"])
    support, begin = [], start
    for fault in faults:
        if begin < fault.start:
            support.append(Window(begin, fault.start))
        begin = fault.end
    if begin < end:
        support.append(Window(begin, end))
    return b.Acquisition(result, pin, role, tuple(portions), "synthetic schema review", run, tuple(support))


def comparison_inputs(spike=1000):
    source = acquisition("online_boutique", "source", [part("source_fit", 420, 19620),
        part("source_calibration", 20040, 26040)], end=27000)
    target = acquisition("train_ticket", "target", [part("target_fit", 420, 2220),
        part("target_calibration", 2640, 6240), part("fault", 6900, 8100, "fault-1"),
        part("healthy", 8520, 10020)], spike=spike)
    return source, target


def test_three_way_benchmark_freezes_preprocessing_and_threshold_only_calibration():
    result = b.run_comparison(comparison_inputs(), PROFILE)
    assert result["declaration_sha256"] == b.digest(result["declaration"])
    assert not result["model_promotion"] and not result["runtime_integration"]
    assert len(result["results"]) == 6
    for kind in ("isolation_forest", "median_iqr"):
        a, adjusted, local = [r for r in result["results"] if r["detector"] == kind]
        assert a["status"] == adjusted["status"] == local["status"] == "COMPLETE"
        assert a["model_id"] == adjusted["model_id"] != local["model_id"]
        assert a["preprocessing"] == adjusted["preprocessing"]
        assert a["threshold"]["observed_exceedance"] <= 0.02
        assert local["threshold"]["rows"] == adjusted["threshold"]["rows"] == 60
        assert a["recall"]["300"]["eligible_episodes"] == 1
        assert a["recall"]["900"]["eligible_episodes"] == 1
    assert json.loads(json.dumps(result, allow_nan=False))["schema"] == "adaptive-comparison-result/2"


def test_fault_values_cannot_change_models_preprocessing_or_cutoffs():
    first = b.run_comparison(comparison_inputs(1000), PROFILE)
    second = b.run_comparison(comparison_inputs(999999), PROFILE)
    for left, right in zip(first["results"], second["results"], strict=True):
        assert left["model_id"] == right["model_id"]
        assert left["threshold"] == right["threshold"]
        assert left["preprocessing"] == right["preprocessing"]
    assert first["declaration_sha256"] != second["declaration_sha256"]


@pytest.mark.parametrize("change", ["role", "hash", "identity", "semantics", "purge", "evidence", "duration", "support"])
def test_reject_leakage_and_contract_mismatch_before_any_fit(monkeypatch, change):
    source, target = comparison_inputs()
    if change == "role":
        target.role = "source_train"
    elif change == "hash":
        target.content_sha256 = source.content_sha256
    elif change == "identity":
        target.result.features.index = target.result.features.index.set_levels(["plain cart"], level="entity")
    elif change == "semantics":
        target.result.features.attrs["feature_contract"]["signal_semantics"]["memory"]["unit"] = "MiB"
    elif change == "purge":
        target.portions = (target.portions[0], part("target_calibration", 2220, 5820), *target.portions[2:])
    elif change == "evidence":
        target.review_evidence = ""
    elif change == "support":
        target.healthy_support = (Window(420, 6900), Window(8520, 10020))
    else:
        target.portions = (replace(target.portions[0], window=Window(420, 1200)), *target.portions[1:])
    monkeypatch.setattr(b, "fit_detector", lambda *args: pytest.fail("fit reached invalid declaration"))
    with pytest.raises((ValueError, KeyError)):
        b.run_comparison((source, target), PROFILE)


def test_unknowns_gaps_and_confirmation_clock_are_counted_honestly():
    def row(t, exceeds, entity="a"):
        return {"entity": entity, "bin_start": t, "exceeds": exceeds}
    rows = [row(0, True), row(60, True), row(120, True), row(180, None),
            row(240, True), row(360, True), row(420, True), row(0, False, "b")]
    metrics = b.measure_bins(rows)
    assert [e["confirmed_at"] for e in metrics["events"]] == [120, 480]
    assert metrics["unknown"] == 1 and metrics["scoreable"] == 7
    assert metrics["false_events_per_scoreable_entity_hour"] == pytest.approx(2 / (7 / 60))
    episode = b.measure_bins(rows, episode="slow", onset=0, end=600)
    assert episode["windows"]["300"]["confirmation_delay_seconds"] == 120
    assert episode["windows"]["900"]["detected"] is None


def test_score_ties_and_short_calibration_are_conservative():
    for values in (np.ones(15), np.arange(15), np.arange(100), np.zeros(100)):
        threshold = b.calibrate(values)
        assert threshold["observed_exceedance"] <= 0.02
        assert threshold["limited_support"] == (len(values) < 50)
    assert b.calibrate(np.arange(15))["exceedances"] == 0
    assert b.calibrate(np.arange(100))["exceedances"] == 2
    with pytest.raises(ValueError):
        b.calibrate(np.array([np.nan]))


def test_social_network_separate_later_recordings_and_open5gs_transfer_only():
    source, _ = comparison_inputs()
    fit = acquisition("social_network", "healthy-a", [part("target_fit", 24420, 25320)], start=24000, end=25440)
    cal = acquisition("social_network", "healthy-b", [part("target_calibration", 36420, 37320)], start=36000, end=37440)
    test = acquisition("social_network", "fault-c", [part("fault", 0, 1200, "sn-fault")], end=1200)
    fiveg = acquisition("open5gs", "5g", [part("healthy", 0, 600), part("fault", 600, 1800, "5g-fault")], end=1800)
    inputs = (source, fit, cal, test, fiveg)
    with pytest.raises(ValueError, match="retrospective"):
        b.run_comparison(inputs, PROFILE)
    result = b.run_comparison(inputs, PROFILE, b.Recipe(mode="retrospective"))
    for record in result["results"]:
        if record["application"] == "social_network":
            assert record["status"] == "COMPLETE"
            if record["experiment"] != "A":
                assert record["threshold"]["rows"] == 15
                assert record["threshold"]["limited_support"]
                assert "not earlier history" in record["history_label"]
        elif record["experiment"] != "A":
            assert record["status"] == "UNAVAILABLE"


def test_missing_rows_become_unknown_and_no_fallback_fitting(monkeypatch):
    source, target = comparison_inputs()
    target.portions = target.portions[2:]
    target.result.features = target.result.features.drop(target.result.features.index[116])
    fitted = []
    original = b.fit_detector
    def spy(*args):
        fitted.append(args[0])
        return original(*args)
    monkeypatch.setattr(b, "fit_detector", spy)
    result = b.run_comparison((source, target), PROFILE)
    assert len(fitted) == 2  # Shared IF and robust baseline only, never target fallback.
    for record in result["results"]:
        if record["experiment"] == "A":
            assert record["runs"][0]["portions"][0]["metrics"]["unknown"] >= 1
        else:
            assert record["status"] == "UNAVAILABLE"


def test_source_entity_balancing_is_bounded_and_deterministic():
    index = pd.MultiIndex.from_tuples([("a", t, "x") for t in range(100)] +
                                     [("b", t, "y") for t in range(10)],
                                     names=["acquisition", "timestamp", "entity"])
    frame = pd.DataFrame({"value": range(110)}, index=index)
    sample, excluded = b.balanced_sample(frame, 20)
    assert excluded == 90 and len(sample) == 20
    assert sample.groupby(level="acquisition").size().to_dict() == {"a": 10, "b": 10}
    pd.testing.assert_frame_equal(sample, b.balanced_sample(frame, 20)[0])
    with pytest.raises(ValueError):
        b.balanced_sample(frame, 0)


def test_run_cluster_uncertainty_does_not_invent_independent_samples():
    metric = b.measure_bins([{"entity": "a", "bin_start": 0, "exceeds": True},
                             {"entity": "a", "bin_start": 60, "exceeds": True}])
    run = {"portions": [{"purpose": "healthy", "metrics": metric}]}
    single = b._run_uncertainty([run])
    assert single["intervals"]["false_events_per_scoreable_entity_hour"]["status"].startswith("UNAVAILABLE")
    double = b._run_uncertainty([run, run])
    assert double["intervals"]["false_events_per_scoreable_entity_hour"]["percentile_95"] == [30, 30]
    assert b._wilson(0, 0) is None
    assert b._wilson(1, 2)[0] < 0.5 < b._wilson(1, 2)[1]


def fixture_spec(tmp_path):
    payload = "time,mem\n" + "".join(f"{t},{100 + t % 7}\n" for t in range(0, 27000, 60))
    path = tmp_path / "metric.csv"
    path.write_text(payload, encoding="utf-8")
    return {"schema": "adaptive-benchmark-input/2", "data_classification": "synthetic",
        "review_evidence": "fabricated input", "profile": {"name": "memory", "columns": ["memory__mean"],
        "physical_floors": [1]}, "acquisitions": [{"adapter": "rcaeval", "path": "metric.csv",
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "scope": {"source": "rcaeval", "application": "online_boutique", "run": "source", "start": 0, "end": 27000},
        "role": "source_train", "time_unit": "seconds", "review_evidence": "fabricated mapping",
        "independence_group": "source", "portions": [
            {"purpose": "source_fit", "window": {"start": 420, "end": 19620}, "evidence": "synthetic healthy"},
            {"purpose": "source_calibration", "window": {"start": 20040, "end": 26040}, "evidence": "synthetic healthy"}],
        "healthy_support": [{"start": 0, "end": 27000}],
        "mappings": {"mem": {"entity": {"namespace": "fixture", "kind": "service", "name": "cart"},
            "rule": {"signal": "memory", "unit": "bytes", "temporality": "gauge", "native_seconds": 60,
                     "evidence": "fixture", "meaning": "working-set memory"}}}}]}


def test_cli_pins_provenance_paths_and_explicit_execution(tmp_path):
    spec = fixture_spec(tmp_path)
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    assert load_declaration(path, sha) == spec
    with pytest.raises(ValueError, match="hash"):
        load_declaration(path, "0" * 64)
    with pytest.raises(SystemExit):
        main(["--spec", str(path), "--sha256", sha, "--output", str(tmp_path / "result.json")])
    with pytest.raises(ValueError, match="provenance"):
        execute(dict(spec, data_classification="unknown"), tmp_path)
    spec["acquisitions"][0]["path"] = "../outside.csv"
    with pytest.raises(ValueError, match="inside"):
        execute(spec, tmp_path)


def test_cli_runs_actual_numeric_adapters_and_never_overwrites(tmp_path, capsys):
    spec = fixture_spec(tmp_path)
    prototype = spec["acquisitions"][0]
    spec["acquisitions"] = []
    for acq in comparison_inputs():
        folder = tmp_path / acq.scope["run"]
        folder.mkdir()
        path = folder / "metrics.json"
        points = [[timestamp.timestamp(), float(value)]
                  for (timestamp, _), value in acq.result.raw.memory.items()]
        path.write_text(json.dumps({"mem": points}), encoding="utf-8")
        item = dict(prototype, path=str(path.relative_to(tmp_path)), scope=acq.scope,
            sha256=hashlib.sha256(path.read_bytes()).hexdigest(), role=acq.role,
            independence_group=acq.independence_group,
            healthy_support=[{"start": w.start, "end": w.end} for w in acq.healthy_support],
            portions=[{"purpose": p.purpose, "window": {"start": p.window.start, "end": p.window.end},
                       "evidence": p.evidence, "episode": p.episode} for p in acq.portions])
        spec["acquisitions"].append(item)
    path = tmp_path / "reviewed-spec.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    output = tmp_path / "benchmark.json"
    argv = ["--spec", str(path), "--sha256", sha, "--output", str(output), "--execute"]
    assert main(argv) == 0
    result = json.loads(output.read_text(encoding="utf-8"))
    assert len(result["results"]) == 6
    assert all(r["status"] == "COMPLETE" for r in result["results"])
    assert json.loads(capsys.readouterr().out)["comparisons"] == 6
    with pytest.raises(ValueError, match="overwrite"):
        main(argv)


@pytest.mark.parametrize("adapter", ["eadro", "open5gs"])
def test_cli_other_numeric_readers_report_unsupported_comparisons_honestly(tmp_path, adapter):
    spec = fixture_spec(tmp_path)
    item = spec["acquisitions"][0]
    item.update(adapter=adapter, role="final_target", portions=[
        {"purpose": "healthy", "window": {"start": 0, "end": 27000}, "evidence": "synthetic healthy"}])
    item["scope"].update(source=adapter, application="social_network" if adapter == "eadro" else "open5gs")
    entity_rule = item["mappings"]["mem"]
    if adapter == "eadro":
        item.update(entity=entity_rule["entity"], timestamp_column="time", mappings={"mem": entity_rule["rule"]})
    else:
        path = tmp_path / "metric.csv"
        path.write_text("timestamp,value,service\n" + "".join(f"{t},100,cart\n" for t in range(0, 27000, 60)), encoding="utf-8")
        item.update(sha256=hashlib.sha256(path.read_bytes()).hexdigest(), rule=entity_rule["rule"],
                    identity_fields=["service"], namespace="fixture", kind="service")
    result = execute(spec, tmp_path)
    assert len(result["results"]) == 6
    assert all(r["status"] == "UNAVAILABLE" for r in result["results"])


@pytest.mark.parametrize("columns,floors", [(("memory__mean__missing",), (1,)),
    (("memory__mean",), (0,)), (("memory__mean", "memory__mean"), (1, 1))])
def test_profile_rejects_masks_and_invalid_scales(columns, floors):
    with pytest.raises(ValueError):
        b.Profile("invalid", columns, floors)


def test_retrospective_mode_cannot_use_later_portion_of_same_fault_acquisition(monkeypatch):
    source, target = comparison_inputs()
    target.portions = (part("fault", 0, 1200, "early-fault"),
                       part("target_fit", 1620, 3420), part("target_calibration", 3840, 7440))
    target.healthy_support = (Window(1200, 10020),)
    monkeypatch.setattr(b, "fit_detector", lambda *args: pytest.fail("fit reached invalid chronology"))
    with pytest.raises(ValueError, match="separate independent"):
        b.run_comparison((source, target), PROFILE, b.Recipe(mode="retrospective"))
