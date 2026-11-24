"""Fabricated metric files only; no public corpus, lab capture or saved model I/O."""

import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from chaosgen.evaluation.public_metric_adapters import (
    Budget, Entity, MetricRule, NumericSeries, Scope, adapt_eadro_csv,
    adapt_open5gs_csv, adapt_rcaeval, assemble, _timestamp,
)
from chaosgen.ml.feature_contract import FEATURE_COLUMNS
from scripts.inventory_eadro_metadata import inventory


def rule(signal="memory", unit="bytes", temporality="gauge", native=60, **kwargs):
    return MetricRule(signal, unit, temporality, native, "synthetic schema witness", signal, **kwargs)


def scope(source="eadro", application="train_ticket", run="run-1"):
    return Scope(source, application, run, 0, 360)


ENTITY = Entity("test", "service", "cart")


def file(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path, hashlib.sha256(path.read_bytes()).hexdigest()


def gauge(values=None):
    return NumericSeries(ENTITY, rule(), list(zip(range(0, 360, 60), values or [0] * 6)), "memory")


def test_three_source_formats_join_to_canonical_contract(tmp_path, monkeypatch):
    metric, digest = file(tmp_path, "metrics.json", json.dumps({"cart_mem": [[t, 0] for t in range(0, 360, 60)],
                                                               "unmapped": [[0, 99]]}))
    opened = []
    original_open = Path.open

    def observed_open(path, *args, **kwargs):
        opened.append(path)
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", observed_open)
    rca = adapt_rcaeval(metric, sha256=digest, scope=scope("rcaeval"),
                        mappings={"cart_mem": (ENTITY, rule())}, time_unit="seconds")
    assert opened == [metric]  # No logs.csv, inject_time.txt or sibling discovery.
    assert rca.report["unmapped_series"] == ["unmapped"]
    wide, digest = file(tmp_path, "service.csv", "time,mem\n" + "".join(f"{t},0\n" for t in range(0, 360, 60)))
    eadro = adapt_eadro_csv(wide, sha256=digest, scope=scope(), entity=ENTITY,
                            timestamp_column="time", time_unit="seconds", mappings={"mem": rule()})
    long, digest = file(tmp_path, "container_memory.csv", "timestamp,value,service,namespace\n"
                        + "".join(f"{t},0,cart,test\n" for t in range(0, 360, 60)))
    open5gs = adapt_open5gs_csv(long, sha256=digest, scope=scope("open5gs", "open5gs"),
                               rule=rule(), identity_fields=("service", "namespace"),
                               namespace="test", kind="service")
    for result in (rca, eadro, open5gs):
        assert tuple(result.features.columns) == FEATURE_COLUMNS
        assert result.raw.memory.eq(0).all()
        assert result.features.memory__mean.dropna().eq(0).all()
        assert result.features.cpu__mean.isna().all()
        projected, quality = result.project(("memory__mean",))
        assert len(projected) == 4
        assert quality.status.tolist() == ["UNKNOWN", "UNKNOWN"] + ["SCOREABLE"] * 4
        assert not result.report["training_started"]
    assert len(set().union(*(set(x.features.index.get_level_values("entity"))
                             for x in (rca, eadro, open5gs)))) == 3


def test_counter_elapsed_conversion_reset_and_gap():
    ticks = list(range(-5, 360, 5))
    counter = [(t, (t + 5) * 2 if t < 120 else (t - 120) * 2) for t in ticks]
    cpu = NumericSeries(ENTITY, rule("cpu", "cpu_seconds", "counter", 5), counter, "cpu")
    result = assemble(scope(), [cpu])
    assert result.raw.cpu.tolist()[:2] == [2, 2]
    assert np.isnan(result.raw.cpu.iloc[2])
    assert result.report["quality"][0]["counter_resets"] == 1
    assert result.report["rules"]["dependency_horizon_seconds"] == 365
    assert result.features.cpu__mean__missing.iloc[2:5].eq(1).all()
    assert result.features.cpu__mean.iloc[5] == 2
    missing = NumericSeries(ENTITY, cpu.rule, [point for point in counter if point[0] != 20], "cpu")
    assert np.isnan(assemble(scope(), [missing]).raw.cpu.iloc[0])


def test_spike_missing_value_and_gap_quality():
    result = assemble(scope(), [gauge([0, 0, 1e15, 0, 0, 0])])
    assert result.raw.memory.iloc[2] == 1e15
    assert result.features.memory__p95.max() > 1e14
    sample = gauge()
    sample.points[2] = (120, np.nan)
    result = assemble(scope(), [sample])
    assert result.raw.memory.isna().sum() == 1
    assert result.features.memory__mean__missing.iloc[2:5].eq(1).all()
    _, quality = result.project(("cpu__mean",))
    assert quality.status.eq("UNKNOWN").all()


def test_duplicates_do_not_add_support_and_conflicts_stop():
    sample = gauge()
    sample.points.append((0, 0))
    result = assemble(scope(), [sample])
    assert result.report["quality"][0]["duplicate_samples"] == 1
    assert len(result.features) == 6
    sample.points.append((0, 4))
    with pytest.raises(ValueError, match="Conflicting"):
        assemble(scope(), [sample])


def test_quantile_is_max_of_source_percentiles_and_is_part_of_contract():
    points = [(t, 10 if t % 60 else 100) for t in range(0, 360, 5)]
    latency = NumericSeries(ENTITY, rule("latency", "milliseconds", "quantile", 5, quantile=0.9), points, "p90")
    result = assemble(scope(), [latency])
    assert result.raw.latency.eq(0.1).all()
    semantics = result.features.attrs["feature_contract"]["signal_semantics"]["latency"]
    assert semantics["quantile"] == 0.9
    assert semantics["bin_aggregation"] == "max_reported_quantile"
    latency95 = NumericSeries(ENTITY, rule("latency", "milliseconds", "quantile", 5, quantile=0.95), points, "p95")
    assert result.features.attrs != assemble(scope(), [latency95]).features.attrs
    with pytest.raises(ValueError, match="explicit additive"):
        assemble(scope(), [latency, NumericSeries(ENTITY, latency.rule, points, "second")])


def test_explicit_sum_requires_all_members_and_never_mixes_units_or_meaning():
    first = gauge()
    second = NumericSeries(ENTITY, rule(), [(t, 5) for t in range(0, 360, 60)], "second")
    with pytest.raises(ValueError, match="explicit additive"):
        assemble(scope(), [first, second])
    first.rule = second.rule = rule(merge="sum")
    result = assemble(scope(), [first, second])
    assert result.raw.memory.eq(5).all()
    second.points[2] = (120, np.nan)
    assert np.isnan(assemble(scope(), [first, second]).raw.memory.iloc[2])
    second.rule = MetricRule("memory", "bytes", "gauge", 60, "fixture", "different meaning", merge="sum")
    with pytest.raises(ValueError, match="Incompatible signal meanings"):
        assemble(scope(), [first, second])


def test_projection_compatibility_excludes_scrape_cadence_and_unused_signals():
    a = assemble(scope(), [gauge()])
    b = assemble(scope(), [NumericSeries(ENTITY, rule(native=5), [(t, 0) for t in range(0, 360, 5)], "mem"),
                           NumericSeries(ENTITY, rule("cpu", "cores"), [(t, 1) for t in range(0, 360, 60)], "cpu")])
    left, _ = a.project(("memory__mean",))
    right, _ = b.project(("memory__mean",))
    assert left.attrs["feature_contract"] == right.attrs["feature_contract"]


@pytest.mark.parametrize("arguments", [
    ("cpu", "percent", "gauge", 5), ("memory", "unknown", "gauge", 5),
    ("memory", "bytes", "gauge", 7), ("request_rate", "requests", "gauge", 5),
    ("errors", "ratio", "counter", 5),
])
def test_unknown_units_or_temporality_refused(arguments):
    with pytest.raises(ValueError):
        rule(*arguments)


@pytest.mark.parametrize("kwargs", [{"quantile": 0.9}, {"merge": "bad"}, {"merge": "sum"}])
def test_invalid_ratio_quantile_or_merge_rule(kwargs):
    with pytest.raises(ValueError):
        rule("errors", "ratio", **kwargs)


@pytest.mark.parametrize("unit,value,expected", [("seconds", 120, 120), ("milliseconds", 120000, 120),
    ("microseconds", 120000000, 120), ("nanoseconds", 120000000000, 120),
    ("iso8601", "1970-01-01T00:02:00+00:00", 120)])
def test_explicit_clock_mapping(unit, value, expected):
    assert _timestamp(value, unit) == expected


@pytest.mark.parametrize("unit,value", [("guessed", 123), ("seconds", "broken"),
    ("seconds", "nan"), ("iso8601", "2022-04-21T10:00:00"), ("iso8601", "bad")])
def test_ambiguous_or_malformed_clock_stops(unit, value):
    with pytest.raises(ValueError):
        _timestamp(value, unit)


def test_file_budgets_pins_and_exact_schema(tmp_path):
    path, digest = file(tmp_path, "service.csv", "time,mem\n0,1\n60,2\n")
    args = dict(sha256=digest, scope=scope(), entity=ENTITY,
                timestamp_column="time", time_unit="seconds", mappings={"mem": rule()})
    for budget in (Budget(bytes=2), Budget(rows=1), Budget(cells=2)):
        with pytest.raises(ValueError, match="budget"):
            adapt_eadro_csv(path, **args, budget=budget)
    with pytest.raises(ValueError, match="hash"):
        adapt_eadro_csv(path, **{**args, "sha256": "0" * 64})
    bad, bad_hash = file(tmp_path, "bad.csv", "time,mem,extra\n0,1,2\n")
    with pytest.raises(ValueError, match="headers"):
        adapt_eadro_csv(bad, **{**args, "sha256": bad_hash})


@pytest.mark.parametrize("body", ["time,mem,mem\n0,1,1\n", "time,message\n0,private\n",
                                         "time,mem\n0,1,2\n", "time,mem\n0\n"])
def test_malformed_or_nonmetric_csv_refused(tmp_path, body):
    path, digest = file(tmp_path, "bad.csv", body)
    with pytest.raises(ValueError):
        adapt_eadro_csv(path, sha256=digest, scope=scope(), entity=ENTITY,
                        timestamp_column="time", time_unit="seconds", mappings={"mem": rule()})


@pytest.mark.parametrize("body", ['{"x":[[0,1]],"x":[[0,2]]}', '{"x":[[0,1,2]]}',
                                          '{"x":{}}', '[]', '{"other":[]}'])
def test_rcaeval_malformed_json_or_missing_series(tmp_path, body):
    path, digest = file(tmp_path, "metrics.json", body)
    with pytest.raises(ValueError):
        adapt_rcaeval(path, sha256=digest, scope=scope("rcaeval"),
                       mappings={"x": (ENTITY, rule())}, time_unit="seconds")


def test_open5gs_label_dropping_namespace_mismatch_and_exclusions(tmp_path):
    path, digest = file(tmp_path, "cpu.csv", "timestamp,value,pod,namespace\n0,0,amf,core\n")
    args = dict(sha256=digest, scope=scope("open5gs", "open5gs"), rule=rule("cpu", "cores"),
                identity_fields=("pod",), namespace="core", kind="pod")
    with pytest.raises(ValueError, match="Every source label"):
        adapt_open5gs_csv(path, **args)
    with pytest.raises(ValueError, match="Namespace"):
        adapt_open5gs_csv(path, **{**args, "identity_fields": ("pod", "namespace"), "namespace": "other"})
    with pytest.raises(ValueError, match="Excluded"):
        adapt_open5gs_csv(tmp_path / "beyla_cpu_usage_rate.csv", **args)


def test_negative_nonfinite_ratio_and_numeric_overflow_are_missing():
    ratio = NumericSeries(ENTITY, rule("errors", "ratio"), [(0, -1), (60, 2), (120, np.inf)], "errors")
    result = assemble(scope(), [ratio])
    assert result.raw.errors.isna().all()
    huge = NumericSeries(ENTITY, rule("memory", "MiB"), [(0, 1e308)], "memory")
    result = assemble(scope(), [huge])
    assert result.raw.memory.isna().all()
    assert result.report["quality"][0]["invalid_samples"] == 1


def test_over_capacity_saturation_is_preserved_as_an_observation():
    sample = NumericSeries(ENTITY, rule("saturation", "ratio"),
                           [(t, 2.5) for t in range(0, 360, 60)], "saturation")
    result = assemble(scope(), [sample])
    assert result.raw.saturation.eq(2.5).all()
    assert result.features.saturation__mean.dropna().eq(2.5).all()


def test_half_open_window_does_not_consume_future_values():
    sample = gauge()
    sample.points.extend([(360, 1e30), (420, 1e30)])
    result = assemble(scope(), [sample])
    assert result.raw.memory.eq(0).all()
    assert result.raw.index.get_level_values("timestamp").max().timestamp() == 300
    assert "available at start + 60s" in result.report["rules"]["bin_interval"]


def test_reviewed_open5gs_identity_join_preserves_original_labels(tmp_path):
    path, digest = file(tmp_path, "memory.csv", "timestamp,value,pod,namespace\n"
                        + "".join(f"{t},4,amf-123,core\n" for t in range(0, 360, 60)))
    key = json.dumps({"pod": "amf-123", "namespace": "core"}, sort_keys=True, separators=(",", ":"))
    args = dict(sha256=digest, scope=scope("open5gs", "open5gs"), rule=rule(),
                identity_fields=("pod", "namespace"), namespace="core", kind="service")
    result = adapt_open5gs_csv(path, **args, entity_bindings={key: Entity("core", "service", "AMF")})
    assert result.report["quality"][0]["series_identity"] == "memory:" + key
    assert json.loads(result.raw.index.get_level_values("entity")[0])["name"] == "AMF"
    with pytest.raises(ValueError, match="Exact reviewed"):
        adapt_open5gs_csv(path, **args, entity_bindings={})
    with pytest.raises(ValueError, match="changes declared"):
        adapt_open5gs_csv(path, **args, entity_bindings={key: Entity("wrong", "service", "AMF")})


def test_no_wrong_source_or_secret_log_path_reads(tmp_path):
    with pytest.raises(ValueError, match="RCAEval"):
        adapt_rcaeval(tmp_path / "metrics.json", sha256="a" * 64, scope=scope(),
                       mappings={}, time_unit="seconds")
    with pytest.raises(ValueError, match="Eadro"):
        adapt_eadro_csv(tmp_path / "service.csv", sha256="a" * 64,
                        scope=scope("rcaeval"), entity=ENTITY, timestamp_column="time",
                        time_unit="seconds", mappings={"mem": rule()})
    with pytest.raises(ValueError, match="numeric metric files"):
        adapt_eadro_csv(tmp_path / "logs" / "service.csv", sha256="a" * 64,
                        scope=scope(), entity=ENTITY, timestamp_column="time",
                        time_unit="seconds", mappings={"mem": rule()})


def test_bad_native_cadence_and_total_json_budget(tmp_path):
    sample = gauge()
    sample.points[1] = (61, 0)
    with pytest.raises(ValueError, match="native grid"):
        assemble(scope(), [sample])
    path, digest = file(tmp_path, "metrics.json", '{"mem":[[0,1],[60,2]]}')
    with pytest.raises(ValueError, match="point budget"):
        adapt_rcaeval(path, sha256=digest, scope=scope("rcaeval"), mappings={"mem": (ENTITY, rule())},
                       time_unit="seconds", budget=Budget(rows=1))


def test_series_window_and_identity_budgets():
    with pytest.raises(ValueError, match="bounded"):
        assemble(scope(), [gauge()], budget=Budget(bins=1))
    with pytest.raises(ValueError, match="point budget"):
        assemble(scope(), [gauge()], budget=Budget(rows=2))
    with pytest.raises(ValueError, match="Duplicate input"):
        assemble(scope(), [gauge(), gauge()])
    for args in (("eadro", "open5gs", "run", 0, 360), ("eadro", "train_ticket", "", 0, 360),
                 ("eadro", "train_ticket", "run", 1, 360)):
        with pytest.raises(ValueError):
            Scope(*args)
    with pytest.raises(ValueError):
        Entity("", "service", "cart")


def test_matrix_product_is_bounded_before_any_series_is_binned(monkeypatch):
    from chaosgen.evaluation import public_metric_adapters as adapter
    monkeypatch.setattr(adapter, "_bins", lambda *args: pytest.fail("Allocated before matrix budget check"))
    first = gauge()
    second = NumericSeries(Entity("test", "service", "other"), rule(), first.points, "second")
    with pytest.raises(ValueError, match="bounded"):
        assemble(scope(), [first, second], budget=Budget(bins=10))


def test_wide_csv_point_product_is_bounded_before_expansion(tmp_path):
    path, digest = file(tmp_path, "wide.csv", "time,memory,cpu\n0,1,2\n60,1,2\n")
    with pytest.raises(ValueError, match="before column expansion"):
        adapt_eadro_csv(path, sha256=digest, scope=scope(), entity=ENTITY,
                        timestamp_column="time", time_unit="seconds",
                        mappings={"memory": rule(), "cpu": rule("cpu", "cores")}, budget=Budget(rows=3))


def test_eadro_inventory_opens_no_payload_and_does_not_invent_coverage(tmp_path, monkeypatch):
    healthy = tmp_path / "TT Dataset" / "no fault"
    healthy.mkdir(parents=True)
    (healthy / "TT.2022-04-21T105158D2022-04-21T130705.tar.xz").write_bytes(b"synthetic archive placeholder")
    monkeypatch.setattr(Path, "open", lambda *args, **kwargs: pytest.fail("Payload opened"))
    result = inventory(tmp_path)
    assert result["files_listed"] == 1
    assert result["payloads_opened"] == 0
    assert result["files"][0]["filename_wall_clock_duration_seconds"] == 8107
    assert result["systems"][0]["documented_duration_confirmed_from_payload"] is False
    with pytest.raises(ValueError, match="budget"):
        inventory(tmp_path, limit=0)
