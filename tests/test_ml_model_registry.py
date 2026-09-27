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
