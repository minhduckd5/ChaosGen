"""Shared pytest fixtures.

The audit trail defaults to the user's config directory; tests must never
append to a developer's real evidence file, so the path is redirected for the
whole session.

Secrets get the same treatment for every test: on 2026-12-01 a test that saved
OPENAI_API_KEY=sk-test-not-real through the real secrets route overwrote the
operator's key twice, because the secrets module binds its file path at import
(patching paths.SECRETS_FILE alone never reached it).
"""

import os
import sys

import pytest

from chaosgen.advisor import report_store
from chaosgen.config import paths
from chaosgen.config import secrets as secrets_module
from chaosgen.storage.audit import AUDIT_PATH_ENV

# The operator's real files, captured before any test patches a path. Only their size and modification time are
# read, never their contents.
_REAL_FILES = (secrets_module._ENV_FILE, paths.SETTINGS_FILE)


def _stat(path):
    try:
        info = os.stat(path)
        return info.st_size, info.st_mtime_ns
    except FileNotFoundError:
        return None


@pytest.fixture(scope="session", autouse=True)
def _real_config_untouched():
    """Fail the run if any test wrote the operator's real secrets or settings."""
    before = {path: _stat(path) for path in _REAL_FILES}
    yield
    changed = [str(path) for path in _REAL_FILES if _stat(path) != before[path]]
    assert not changed, f"tests changed the operator's real config files: {changed}"


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def _isolate_secrets(tmp_path_factory, monkeypatch):
    secrets_dir = tmp_path_factory.mktemp("secrets-home")  # outside tmp_path: some tests assert it stays empty
    monkeypatch.setattr(secrets_module, "_ENV_FILE", secrets_dir / ".env")
    monkeypatch.setattr(secrets_module, "_CHAOSGEN_DIR", secrets_dir)
    monkeypatch.setattr(paths, "SECRETS_FILE", secrets_dir / ".env")


@pytest.fixture(autouse=True)
def _no_background_generation(monkeypatch):
    """An Analyze of a host system starts scenario generation in a background thread that builds the configured
    model provider. In tests that thread outlives its test and raced others that patch openai.OpenAI (12-01), so it
    is off; tests/test_host_proposals.py exercises the real function explicitly."""
    from chaosgen.api.routes import host_faults

    monkeypatch.setattr(host_faults, "auto_generate",
                        lambda *a, **k: {"status": "off", "reason": "Automatic generation is off in tests."})


@pytest.fixture(autouse=True)
def _isolate_audit_log(tmp_path, monkeypatch, request):
    monkeypatch.setenv(AUDIT_PATH_ENV, str(tmp_path / "audit_events.jsonl"))
    monkeypatch.setenv("CHAOSGEN_QUEUE_FILE", str(tmp_path / "run_queue.json"))
    monkeypatch.setenv("CHAOSGEN_BATCH_TEMPLATES_FILE", str(tmp_path / "batch_templates.json"))
    monkeypatch.setenv("CHAOSGEN_TEMPLATES_FILE", str(tmp_path / "templates.json"))
    from chaosgen.advisor import promoted_store
    monkeypatch.setattr(promoted_store, "_default_store", promoted_store.PromotedStore(tmp_path / "promoted_scenarios.json"))
    monkeypatch.setenv("CHAOSGEN_HOST_PROPOSALS_FILE", str(tmp_path / "host_proposals.json"))
    monkeypatch.setenv("CHAOSGEN_CATALOG_LOOKUPS_FILE", str(tmp_path / "catalog_lookups.jsonl"))
    # MODIFIED: verdict persistence must not overwrite the operator's last run.
    monkeypatch.setattr(report_store, "LAST_VERDICT_FILE", tmp_path / "last_verdict.json")
    if getattr(sys, "_repository_synthetic_guard", False):
        from tests.synthetic_fixtures import write_export, write_journals
        monkeypatch.setattr(paths, "CONFIG_DIR", tmp_path / "config")
        monkeypatch.setattr(paths, "SETTINGS_FILE", tmp_path / "config/settings.yaml")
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
