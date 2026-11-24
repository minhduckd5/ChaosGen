"""Isolated fabricated local-native fixtures; no public data or saved models."""
from dataclasses import replace
import io
import json
import tarfile

import numpy as np
import pandas as pd
import pytest

from chaosgen.evaluation import adaptive_benchmark as b
from chaosgen.evaluation.corpus_contract import Window
from chaosgen.evaluation.local_numeric import (
    CHANNELS, DOMAIN, NATIVE_COLUMNS, NATIVE_VALUE_COLUMNS, assemble_local, rolling_native,
)
from chaosgen.evaluation.public_metric_adapters import Scope
from chaosgen.ml.feature_contract import SIGNALS, rolling_feature_frame, FeatureContract
from scripts.run_eadro_local_benchmark import HEALTHY, archive_metrics, read_label, prepare
from tests.test_adaptive_benchmark import comparison_inputs, PROFILE


def payload(start, end, *, gap=None, spike=None):
    header = ",".join(("timestamp", *CHANNELS)) + "\n"
    rows = [str(t) + "," + ",".join(str((10000 if t == spike else 1 + (t // 60) % 7) * (i + 1))
            for i in range(7)) + "\n" for t in range(start, end) if t != gap]
    return (header + "".join(rows)).encode()


def native_acquisition(run, start, end, portions, *, spike=None):
    result = assemble_local(Scope("eadro", "train_ticket", run, start, end),
                            {"ts-auth-service": payload(start, end, spike=spike)})
    support = (Window(start, end),) if not any(p.purpose == "fault" for p in portions) else ()
    return b.Acquisition(result, b.digest({"run": run, "inputs": result.report["inputs"]}), "final_target",
                         tuple(portions), "fabricated schema/label review", run, support)


def native_inputs():
    fit = native_acquisition("fit", 24000, 32100, [
        b.Portion("target_fit", Window(24420, 26220), "fixture healthy"),
        b.Portion("target_calibration", Window(26640, 30240), "fixture healthy")])
    test = native_acquisition("fault", 0, 1800, [b.Portion("fault", Window(60, 1200), "fixture fault", "f",
                              18.5, 1200.0)], spike=200)
    return fit, test


def local_profile():
    return b.Profile("native-fixture/1", NATIVE_VALUE_COLUMNS, lane="local_only_unknown", local_scope=DOMAIN)


def test_native_rolling_has_exact_existing_arithmetic_without_physical_aliases():
    index = pd.date_range("2022-01-01", periods=12, freq="60s", tz="UTC")
    raw = pd.DataFrame({c: np.array([0, 0, 1, 5, 999, np.nan, 0, 0, 2, 3, 4, 5], float) * (i + 1)
                        for i, c in enumerate(CHANNELS)}, index=index)
    native = rolling_native(raw)
    canonical = pd.DataFrame(np.nan, columns=SIGNALS, index=index)
    for signal, channel in zip(SIGNALS, CHANNELS):
        canonical[signal] = raw[channel]
    expected = rolling_feature_frame(canonical, FeatureContract(reset_on_missing=True))
    for signal, channel in zip(SIGNALS, CHANNELS):
        for stat in ("mean", "std", "roc", "p95"):
            np.testing.assert_array_equal(native[f"native__{channel}__{stat}"], expected[f"{signal}__{stat}"])
    assert tuple(native.columns) == NATIVE_COLUMNS


def test_native_zero_spike_gaps_and_unknown_units_are_preserved():
    scope = Scope("eadro", "train_ticket", "fixture", 0, 600)
    result = assemble_local(scope, {"ts-auth-service": payload(0, 600, gap=360, spike=200)})
    assert result.report["physical_units_verified"] is False
    assert result.report["inputs"][0]["missing_native_seconds"] == 1
    assert result.raw.cpu_usage_system.max() > 100
    values, quality = result.project(("native__cpu_usage_system__mean",))
    assert len(quality) == 10 and quality.status.eq("UNKNOWN").sum() >= 5
    assert not values.empty
    with pytest.raises(ValueError):
        result.project(("memory__mean",))
    with pytest.raises(ValueError):
        result.project(("native__cpu_usage_system__mean__missing",))


def test_local_lane_runs_only_C_and_native_scoring_checks_scope(monkeypatch):
    inputs, profile = native_inputs(), local_profile()
    fitted = []
    original = b.fit_detector
    def spy(kind, *args):
        fitted.append(kind)
        return original(kind, *args)
    monkeypatch.setattr(b, "fit_detector", spy)
    result = b.run_comparison(inputs, profile, b.Recipe(mode="retrospective"))
    assert fitted == ["isolation_forest", "median_iqr"]
    assert result["lane"] == "local_only_unknown"
    for record in result["results"]:
        if record["experiment"] == "C":
            assert record["status"] == "COMPLETE"
            assert record["threshold"]["observed_exceedance"] <= 0.02
            assert record["runs"][0]["portions"][0]["exact_onset_seconds"] == 18.5
        else:
            assert record["status"] == "UNAVAILABLE" and "LOCAL_ONLY_UNKNOWN_UNITS" in record["reason"]
    model = b.fit_detector("median_iqr", np.ones((12, 28)), profile, b.Recipe())
    for scope in (None, "another-deployment"):
        with pytest.raises(ValueError, match="scope"):
            model.scores(np.ones((2, 28)), local_scope=scope)
    assert np.isfinite(model.scores(np.ones((2, 28)), local_scope=DOMAIN)).all()


@pytest.mark.parametrize("case", ["source", "domain", "physical", "native_aliased_physical"])
def test_native_cannot_enter_shared_or_cross_domain_paths_before_fit(monkeypatch, case):
    fit, test = native_inputs()
    inputs, profile = (fit, test), local_profile()
    if case == "source":
        fit.role = "source_train"
    elif case == "domain":
        test.result.report["local_scope"] = "another-domain"
    elif case == "physical":
        inputs = (comparison_inputs()[0], fit, test)
    else:
        profile = PROFILE
    monkeypatch.setattr(b, "fit_detector", lambda *args: pytest.fail("Prohibited fit reached"))
    with pytest.raises(ValueError):
        b.run_comparison(inputs, profile, b.Recipe(mode="retrospective"))


@pytest.mark.parametrize("onset,delay", [(18.5, 161.5), (60.0, 120.0), (60.001, 179.999)])
def test_exact_fault_onsets_do_not_round_and_exclude_partial_onset_bin(onset, delay):
    rows = [{"entity": "a", "bin_start": t, "exceeds": True} for t in range(0, 1200, 60)]
    result = b.measure_bins(rows, episode="fault", onset=onset, end=1200)
    assert result["windows"]["300"]["confirmation_delay_seconds"] == pytest.approx(delay)
    assert result["events"][0]["confirmed_at"] >= onset + 120


def test_competing_fault_censors_secondary_and_delay_boundary_is_exact():
    rows = [{"entity": "a", "bin_start": t, "exceeds": True} for t in (240, 300)]
    before = b.measure_bins(rows, episode="f", onset=59.999, end=1000)
    after = b.measure_bins(rows, episode="f", onset=60.001, end=1000)
    assert before["windows"]["300"]["detected"] is False
    assert after["windows"]["300"]["detected"] is True
    censored = b.measure_bins(rows, episode="f", onset=18.5, end=720.5)
    assert censored["windows"]["900"]["status"] == "UNAVAILABLE_INCOMPLETE_FOLLOWUP"


def test_fractional_onset_validation_accepts_separate_exact_clock_and_rejects_rounded_metadata():
    _, test = native_inputs()
    b._validate((test,), local_profile(), b.Recipe())
    test.portions = (replace(test.portions[0], onset_seconds=61.5),)
    with pytest.raises(ValueError, match="Exact onset"):
        b._validate((test,), local_profile(), b.Recipe())


def test_archive_reader_never_opens_log_or_trace_member_payload(tmp_path, monkeypatch):
    acquisition = "TT.2022-04-21T105158D2022-04-21T130705"
    archive_path = tmp_path / "healthy.tar.xz"
    numeric = payload(0, 360)
    with tarfile.open(archive_path, "w:xz") as archive:
        for name, data in ((acquisition + "/metrics/ts-auth-service.csv", numeric),
                           (acquisition + "/logs.json", b"fabricated forbidden log marker"),
                           (acquisition + "/spans.json", b"fabricated forbidden trace marker")):
            member = tarfile.TarInfo(name)
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
    original = tarfile.TarFile.extractfile
    opened = []
    def checked(archive, member):
        opened.append(member.name)
        assert "/metrics/" in member.name
        return original(archive, member)
    monkeypatch.setattr(tarfile.TarFile, "extractfile", checked)
    assert archive_metrics(archive_path, acquisition) == {"ts-auth-service": numeric}
    assert len(opened) == 1


def test_label_overlap_and_unsupported_fault_types_are_rejected(tmp_path):
    path = tmp_path / "labels.json"
    value = {"start": 0.25, "end": 1000.5, "faults": [
        {"name": "dockercomposemanifests_ts-auth-service_1", "fault": "cpu_load", "start": 18.5, "duration": 600}]}
    path.write_text(json.dumps(value), encoding="utf-8")
    assert read_label(path)[0] == value
    value["faults"].append(dict(value["faults"][0], start=200))
    path.write_text(json.dumps(value), encoding="utf-8")
    with pytest.raises(ValueError):
        read_label(path)


def test_native_duplicate_conflict_and_header_changes_fail_closed():
    scope = Scope("eadro", "train_ticket", "f", 0, 360)
    content = payload(0, 360)
    header, row, remainder = content.split(b"\n", 2)
    with pytest.raises(ValueError, match="duplicate"):
        assemble_local(scope, {"ts-auth-service": header + b"\n" + row + b"\n" + row.replace(b",1,", b",2,", 1) + b"\n" + remainder})
    with pytest.raises(ValueError, match="header"):
        assemble_local(scope, {"ts-auth-service": content.replace(b"memory_usage", b"memory_mib", 1)})


def test_complete_local_preparation_combines_services_without_fake_acquisition_splits(tmp_path):
    root = tmp_path / "TT Dataset"
    (root / "no fault").mkdir(parents=True)
    (root / "data").mkdir()
    for name, start in zip(HEALTHY, (24000, 36000)):
        labels = {"start": start + 0.25, "end": start + 8100.5, "faults": []}
        (root / "no fault" / ("TT.fault-" + name[3:] + ".json")).write_text(json.dumps(labels), encoding="utf-8")
        with tarfile.open(root / "no fault" / (name + ".tar.xz"), "w:xz") as archive:
            for service in ("ts-auth-service", "ts-travel-service"):
                data = payload(start, start + 8100)
                member = tarfile.TarInfo(name + "/metrics/" + service + ".csv")
                member.size = len(data)
                archive.addfile(member, io.BytesIO(data))
    name = "TT.2022-04-17T212101D2022-04-17T230842"
    folder = root / "data" / name / "metrics"
    folder.mkdir(parents=True)
    for service in ("ts-auth-service", "ts-travel-service"):
        (folder / (service + ".csv")).write_bytes(payload(0, 1800))
    label = {"start": 0.25, "end": 1800.5, "faults": [
        {"name": "dockercomposemanifests_ts-auth-service_1", "fault": "cpu_load", "start": 18.5, "duration": 600}]}
    (root / "data" / ("TT.fault-" + name[3:] + ".json")).write_text(json.dumps(label), encoding="utf-8")
    acquisitions, profile, manifest = prepare(root)
    assert len(acquisitions) == 3 and not manifest["excluded"]
    assert all(len(a.result.report["inputs"]) == 2 for a in acquisitions)
    assert len(acquisitions[-1].result.features.index.get_level_values("entity").unique()) == 2
    b._validate(acquisitions, profile, b.Recipe(mode="retrospective"))


def test_execution_json_hash_matches_exact_disk_bytes_without_overwrite(tmp_path):
    import hashlib
    from scripts.run_eadro_local_benchmark import _save_json

    path = tmp_path / "receipt.json"
    pin = _save_json(path, {"status": "complete", "rows": [1, 2]})
    stored = path.read_bytes()
    assert pin == hashlib.sha256(stored).hexdigest()
    assert b"\r\n" not in stored and stored.endswith(b"\n")
    with pytest.raises(FileExistsError):
        _save_json(path, {"status": "changed"})
    assert path.read_bytes() == stored
