from pathlib import Path

from chaosgen.ml import model_registry


def test_model_discovery_is_independent_of_working_directory(monkeypatch, tmp_path) -> None:
    project = tmp_path / "project"
    nested = project / "models" / "per"
    nested.mkdir(parents=True)
    model = nested / "service.joblib"
    model.write_bytes(b"model")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()

    monkeypatch.setattr(model_registry, "PROJECT_ROOT", project)
    monkeypatch.setattr(model_registry, "CONFIG_DIR", tmp_path / "config")
    monkeypatch.chdir(elsewhere)

    items = model_registry.discover_ml_models()

    assert items[0] == {"label": "None (Dynamic Fit)", "path": ""}
    assert items[1] == {"label": str(Path("per") / "service.joblib"), "path": str(model.resolve())}


def test_model_discovery_deduplicates_overlapping_roots(monkeypatch, tmp_path) -> None:
    models = tmp_path / "models"
    models.mkdir()
    model = models / "baseline.joblib"
    model.write_bytes(b"model")

    monkeypatch.setattr(model_registry, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(model_registry, "CONFIG_DIR", tmp_path)
    monkeypatch.chdir(tmp_path)

    items = model_registry.discover_ml_models(extra_paths=[model])

    assert [item["path"] for item in items].count(str(model.resolve())) == 1


def test_live_model_catalog_requires_reviewed_metadata_bound_to_artifact(tmp_path):
    import hashlib
    import json

    from chaosgen.ml.feature_engineering import ENTITY_FEATURE_SEMANTICS_VERSION

    artifact = tmp_path / "detector.joblib"
    artifact.write_bytes(b"synthetic model bytes")
    model = {"label": artifact.name, "path": str(artifact)}
    sidecar = artifact.with_suffix(".manifest.json")
    assert model_registry.describe_ml_model(model, "entity_keyed")["group"] == "research"
    sidecar.write_text(json.dumps({
        "schema": "chaosgen-live-model/1", "owner_reviewed": True,
        "training_source": "synthetic fixture", "feature_layout": "entity_keyed",
        "feature_semantics_version": ENTITY_FEATURE_SEMANTICS_VERSION,
        "fit_start": "2026-01-01T00:00:00+00:00",
        "fit_end": "2026-01-01T01:00:00+00:00",
        "artifact_sha256": hashlib.sha256(b"synthetic model bytes").hexdigest(),
    }), encoding="utf-8")
    assert model_registry.describe_ml_model(model, "wide")["group"] == "research"
    assert model_registry.describe_ml_model(model, "entity_keyed")["group"] == "candidate"
    artifact.write_bytes(b"changed")
    assert model_registry.describe_ml_model(model, "entity_keyed")["group"] == "research"
