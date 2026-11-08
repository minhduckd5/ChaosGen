"""Static SPA routes cannot read an invented private file beside the web build."""
from types import SimpleNamespace

from fastapi.testclient import TestClient
from chaosgen.api import app as application


def test_spa_serves_build_but_refuses_path_escape(tmp_path, monkeypatch):
    monkeypatch.setattr(application, "__file__", str(tmp_path / "chaosgen/api/app.py"))
    dist = tmp_path / "web/dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("synthetic built UI", encoding="utf-8")
    (tmp_path / "private.txt").write_text("synthetic private sentinel", encoding="utf-8")
    with TestClient(application.create_app(orchestrator=SimpleNamespace())) as client:
        assert client.get("/").text == "synthetic built UI"
        assert client.get("/telemetry").text == "synthetic built UI"
        for path in ("/%2e%2e/%2e%2e/private.txt", "/C:%5cprivate.txt", "/%5c%5csynthetic.invalid%5cshare%5cprivate.txt"):
            response = client.get(path)
            assert response.status_code == 404
            assert "synthetic private sentinel" not in response.text
