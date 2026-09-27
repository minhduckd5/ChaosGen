"""Shared pytest fixtures.

The audit trail defaults to the user's config directory; tests must never
append to a developer's real evidence file, so the path is redirected for the
whole session.
"""

import pytest

from chaosgen.storage.audit import AUDIT_PATH_ENV
from chaosgen.advisor import report_store


@pytest.fixture(autouse=True)
def _isolate_audit_log(tmp_path, monkeypatch):
    monkeypatch.setenv(AUDIT_PATH_ENV, str(tmp_path / "audit_events.jsonl"))
    # MODIFIED: verdict persistence must not overwrite the operator's last run.
    monkeypatch.setattr(report_store, "LAST_VERDICT_FILE", tmp_path / "last_verdict.json")
    yield
