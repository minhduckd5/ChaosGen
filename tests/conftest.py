"""Shared pytest fixtures.

The audit trail defaults to the user's config directory; tests must never
append to a developer's real evidence file, so the path is redirected for the
whole session.
"""

import pytest
import sys

from chaosgen.storage.audit import AUDIT_PATH_ENV
from chaosgen.advisor import report_store


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def _isolate_audit_log(tmp_path, monkeypatch, request):
    monkeypatch.setenv(AUDIT_PATH_ENV, str(tmp_path / "audit_events.jsonl"))
    monkeypatch.setenv("CHAOSGEN_QUEUE_FILE", str(tmp_path / "run_queue.json"))
    monkeypatch.setenv("CHAOSGEN_BATCH_TEMPLATES_FILE", str(tmp_path / "batch_templates.json"))
    # MODIFIED: verdict persistence must not overwrite the operator's last run.
    monkeypatch.setattr(report_store, "LAST_VERDICT_FILE", tmp_path / "last_verdict.json")
    if getattr(sys, "_repository_synthetic_guard", False):
        from chaosgen.config import paths
        from tests.synthetic_fixtures import write_export, write_journals
        monkeypatch.setattr(paths, "CONFIG_DIR", tmp_path / "config")
        monkeypatch.setattr(paths, "SETTINGS_FILE", tmp_path / "config/settings.yaml")
        monkeypatch.setattr(paths, "SECRETS_FILE", tmp_path / "config/.env")
        module = request.module
        if module.__name__.rsplit(".", 1)[-1] in {
            "test_ctk_journal_verdict", "test_run_catalog", "test_verdict_alignment"
        }:
            monkeypatch.setattr(module, "FIXTURES", write_journals(tmp_path / "invented-journals"))
        if module.__name__.rsplit(".", 1)[-1] == "test_gui_analysis_pipeline":
            monkeypatch.setattr(module, "FIXTURE", write_export(tmp_path / "invented-export", samples=20))
            monkeypatch.chdir(tmp_path)
            (tmp_path / "scratch").mkdir()
    yield
