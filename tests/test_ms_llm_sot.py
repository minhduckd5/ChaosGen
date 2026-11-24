"""MS-LLM-SOT Slice 1 — provider cascade + no silent Ollama fallback."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from chaosgen.api.app import create_app
from chaosgen.config.llm_resolve import LLMProviderUnresolved, resolve_llm_provider
from chaosgen.config.secrets import MissingAPIKeyError
from chaosgen.config.settings import ChaosGenSettings
from chaosgen.gui.analysis_pipeline import AnalysisResult
from chaosgen.orchestrator import ChaosOrchestrator
from chaosgen.schemas.scenarios import AdvisorReport

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

_HEADERS = {"X-Operator-Name": "sot-operator"}


@dataclass
class _FakeResult:
    metric_series: int = 0
    log_streams: int = 0
    clusters: list = field(default_factory=list)
    report: AdvisorReport = field(
        default_factory=lambda: AdvisorReport(anomalies_found=0)
    )


@pytest.fixture
def client() -> TestClient:
    app = create_app(orchestrator=ChaosOrchestrator(), mutating_lock=threading.Lock())
    with TestClient(app) as test_client:
        yield test_client


class TestResolveLlmProvider:
    def test_request_wins_over_settings(self) -> None:
        provider, source = resolve_llm_provider(
            "openai", settings_value="anthropic"
        )
        assert provider == "openai"
        assert source == "request"

    def test_settings_when_request_empty(self) -> None:
        provider, source = resolve_llm_provider(None, settings_value="anthropic")
        assert provider == "anthropic"
        assert source == "settings"

    def test_both_empty_raises(self) -> None:
        with pytest.raises(LLMProviderUnresolved):
            resolve_llm_provider("", settings_value="  ")

    def test_from_settings_object(self) -> None:
        settings = ChaosGenSettings(llm_provider="groq")
        provider, source = resolve_llm_provider(None, settings=settings)
        assert provider == "groq"
        assert source == "settings"


class TestBuildProviderNoFallback:
    def test_openai_missing_key_raises(self) -> None:
        from chaosgen.advisor.llm_advisor import build_provider

        with patch(
            "chaosgen.advisor.llm_advisor.get_key",
            side_effect=MissingAPIKeyError("openai", "OPENAI_API_KEY"),
        ):
            with pytest.raises(MissingAPIKeyError):
                build_provider("openai")

    def test_anthropic_missing_key_raises(self) -> None:
        from chaosgen.advisor.llm_advisor import build_provider

        with patch(
            "chaosgen.advisor.llm_advisor.get_key",
            side_effect=MissingAPIKeyError("anthropic", "ANTHROPIC_API_KEY"),
        ):
            with pytest.raises(MissingAPIKeyError):
                build_provider("anthropic")


class TestAnalyzeCascade:
    def test_uses_settings_provider_when_body_omits(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: dict[str, Any] = {}

        def fake_pipeline(req: Any) -> _FakeResult:
            captured["llm_provider"] = req.llm_provider
            captured["llm_model"] = req.llm_model
            return _FakeResult()

        monkeypatch.setattr(
            "chaosgen.api.routes.telemetry.load_settings",
            lambda: ChaosGenSettings(llm_provider="anthropic", llm_model="claude-haiku-4-5"),
        )
        monkeypatch.setattr(
            "chaosgen.api.routes.telemetry.run_gui_analysis_pipeline",
            fake_pipeline,
        )
        monkeypatch.setattr(
            "chaosgen.api.routes.telemetry.resolve_prometheus_url",
            lambda: None,
        )
        monkeypatch.setattr(
            "chaosgen.api.routes.telemetry.resolve_loki_url",
            lambda: None,
        )

        resp = client.post(
            "/v1/telemetry/analyze",
            json={"source": "live", "lookback_hours": 1},
            headers=_HEADERS,
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert captured["llm_provider"] == "anthropic"
        assert captured["llm_provider"] != "ollama"
        assert data["llm_provider"] == "anthropic"
        assert data["llm_provider_source"] == "settings"

    def test_body_provider_wins(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: dict[str, Any] = {}

        def fake_pipeline(req: Any) -> _FakeResult:
            captured["llm_provider"] = req.llm_provider
            return _FakeResult()

        monkeypatch.setattr(
            "chaosgen.api.routes.telemetry.load_settings",
            lambda: ChaosGenSettings(llm_provider="anthropic"),
        )
        monkeypatch.setattr(
            "chaosgen.api.routes.telemetry.run_gui_analysis_pipeline",
            fake_pipeline,
        )
        monkeypatch.setattr(
            "chaosgen.api.routes.telemetry.resolve_prometheus_url",
            lambda: None,
        )
        monkeypatch.setattr(
            "chaosgen.api.routes.telemetry.resolve_loki_url",
            lambda: None,
        )

        resp = client.post(
            "/v1/telemetry/analyze",
            json={"source": "live", "lookback_hours": 1, "llm_provider": "openai"},
            headers=_HEADERS,
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert captured["llm_provider"] == "openai"
        assert data["llm_provider"] == "openai"
        assert data["llm_provider_source"] == "request"

    def test_both_empty_returns_4xx(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "chaosgen.api.routes.telemetry.load_settings",
            lambda: ChaosGenSettings(llm_provider=""),
        )
        monkeypatch.setattr(
            "chaosgen.api.routes.telemetry.resolve_prometheus_url",
            lambda: None,
        )
        monkeypatch.setattr(
            "chaosgen.api.routes.telemetry.resolve_loki_url",
            lambda: None,
        )

        resp = client.post(
            "/v1/telemetry/analyze",
            json={"source": "live", "lookback_hours": 1},
            headers=_HEADERS,
        )
        assert resp.status_code in (400, 422)
        assert "provider" in str(resp.json()["detail"]).lower()

    def test_missing_key_returns_4xx_not_ollama(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def boom(_req: Any) -> AnalysisResult:
            raise MissingAPIKeyError("anthropic", "ANTHROPIC_API_KEY")

        monkeypatch.setattr(
            "chaosgen.api.routes.telemetry.load_settings",
            lambda: ChaosGenSettings(llm_provider="anthropic"),
        )
        monkeypatch.setattr(
            "chaosgen.api.routes.telemetry.run_gui_analysis_pipeline",
            boom,
        )
        monkeypatch.setattr(
            "chaosgen.api.routes.telemetry.resolve_prometheus_url",
            lambda: None,
        )
        monkeypatch.setattr(
            "chaosgen.api.routes.telemetry.resolve_loki_url",
            lambda: None,
        )

        resp = client.post(
            "/v1/telemetry/analyze",
            json={"source": "live", "lookback_hours": 1},
            headers=_HEADERS,
        )
        assert resp.status_code in (400, 422)
        detail = str(resp.json()["detail"]).lower()
        assert "anthropic" in detail or "api key" in detail or "anthropic_api_key" in detail
        assert resp.status_code != 500

    def test_missing_key_does_not_emit_llm_resolve_audit(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """422 path must not write llm_resolve (success-shaped) audit."""
        emitted: list[tuple] = []

        def boom(_req: Any) -> AnalysisResult:
            raise MissingAPIKeyError("anthropic", "ANTHROPIC_API_KEY")

        def capture_emit(self: Any, event_type: str, **fields: Any) -> None:
            emitted.append((event_type, fields))

        monkeypatch.setattr(
            "chaosgen.api.routes.telemetry.load_settings",
            lambda: ChaosGenSettings(llm_provider="anthropic"),
        )
        monkeypatch.setattr(
            "chaosgen.api.routes.telemetry.run_gui_analysis_pipeline",
            boom,
        )
        monkeypatch.setattr(
            "chaosgen.api.routes.telemetry.resolve_prometheus_url",
            lambda: None,
        )
        monkeypatch.setattr(
            "chaosgen.api.routes.telemetry.resolve_loki_url",
            lambda: None,
        )
        monkeypatch.setattr(
            ChaosOrchestrator,
            "_audit_emit",
            capture_emit,
        )

        resp = client.post(
            "/v1/telemetry/analyze",
            json={"source": "live", "lookback_hours": 1},
            headers=_HEADERS,
        )
        assert resp.status_code == 422
        assert not any(et == "llm_resolve" for et, _ in emitted)


class TestChatCascade:
    def test_chat_uses_settings_provider(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("CHAOSGEN_CHAT_STUB", raising=False)
        captured: dict[str, str] = {}

        def fake_complete(provider_name: str, *_a: Any, **_k: Any) -> str:
            captured["provider"] = provider_name
            return "ok reply without cards"

        monkeypatch.setattr(
            "chaosgen.config.settings.load_settings",
            lambda: ChaosGenSettings(llm_provider="anthropic"),
        )
        monkeypatch.setattr(
            "chaosgen.api.routes.chat._complete_chat_text",
            fake_complete,
        )

        resp = client.post(
            "/v1/chat",
            json={"messages": [{"role": "user", "content": "hi"}]},
        )
        assert resp.status_code == 200, resp.text
        assert captured["provider"] == "anthropic"

    def test_chat_stream_uses_settings_provider(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("CHAOSGEN_CHAT_STUB", raising=False)
        captured: dict[str, str] = {}

        def fake_complete(provider_name: str, *_a: Any, **_k: Any) -> str:
            captured["provider"] = provider_name
            return "stream ok"

        monkeypatch.setattr(
            "chaosgen.config.settings.load_settings",
            lambda: ChaosGenSettings(llm_provider="groq"),
        )
        monkeypatch.setattr(
            "chaosgen.config.secrets.provider_credential_status",
            lambda _p: (True, "ok"),
        )
        monkeypatch.setattr(
            "chaosgen.api.routes.chat._complete_chat_text",
            fake_complete,
        )

        resp = client.post(
            "/v1/chat/stream",
            json={"messages": [{"role": "user", "content": "hi"}]},
        )
        assert resp.status_code == 200, resp.text
        assert captured["provider"] == "groq"

    def test_chat_body_provider_wins(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("CHAOSGEN_CHAT_STUB", raising=False)
        captured: dict[str, str] = {}

        def fake_complete(provider_name: str, *_a: Any, **_k: Any) -> str:
            captured["provider"] = provider_name
            return "ok"

        monkeypatch.setattr(
            "chaosgen.config.settings.load_settings",
            lambda: ChaosGenSettings(llm_provider="anthropic"),
        )
        monkeypatch.setattr(
            "chaosgen.api.routes.chat._complete_chat_text",
            fake_complete,
        )

        resp = client.post(
            "/v1/chat",
            json={
                "messages": [{"role": "user", "content": "hi"}],
                "provider": "openai",
            },
        )
        assert resp.status_code == 200
        assert captured["provider"] == "openai"

    def test_chat_both_empty_4xx(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("CHAOSGEN_CHAT_STUB", raising=False)
        monkeypatch.setattr(
            "chaosgen.config.settings.load_settings",
            lambda: ChaosGenSettings(llm_provider=""),
        )
        resp = client.post(
            "/v1/chat",
            json={"messages": [{"role": "user", "content": "hi"}]},
        )
        assert resp.status_code in (400, 422)

    def test_chat_missing_key_4xx_not_stub(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("CHAOSGEN_CHAT_STUB", raising=False)

        def boom(provider_name: str, *_a: Any, **_k: Any) -> str:
            raise MissingAPIKeyError(provider_name, "ANTHROPIC_API_KEY")

        monkeypatch.setattr(
            "chaosgen.config.settings.load_settings",
            lambda: ChaosGenSettings(llm_provider="anthropic"),
        )
        monkeypatch.setattr(
            "chaosgen.api.routes.chat._complete_chat_text",
            boom,
        )

        resp = client.post(
            "/v1/chat",
            json={"messages": [{"role": "user", "content": "hi"}]},
        )
        assert resp.status_code in (400, 422)
        body = resp.json()
        assert body.get("stubbed") is not True


class TestCliMissingKey:
    def test_generate_from_analysis_click_exception(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Call site 1: `_generate_from_analysis` (analyze → generate path ~706)."""
        import click

        from chaosgen.cli import _generate_from_analysis

        def boom(*_a: Any, **_k: Any) -> None:
            raise MissingAPIKeyError("openai", "OPENAI_API_KEY")

        monkeypatch.setattr(
            "chaosgen.advisor.pipeline.run_advisor_pipeline",
            boom,
        )
        monkeypatch.setattr(
            "chaosgen.discovery.resolve_discovery_report",
            lambda **_k: MagicMock(),
        )
        monkeypatch.setattr(
            "chaosgen.advisor.context_builder.ContextBuilder",
            lambda *_a, **_k: MagicMock(build=lambda: MagicMock()),
        )
        monkeypatch.setattr(
            "chaosgen.config.scope.scope_notice",
            lambda: "scope",
        )

        settings = ChaosGenSettings(llm_provider="openai")
        with pytest.raises(click.ClickException) as exc_info:
            _generate_from_analysis(
                settings=settings,
                clusters=[],
                summaries=[MagicMock()],
                lookback_hours=1.0,
                provider="openai",
                model=None,
                top_n=None,
                output="table",
                config_path=None,
            )
        msg = str(exc_info.value).lower()
        assert "openai" in msg or "api" in msg or "key" in msg

    def test_generate_command_inline_pipeline_click_exception(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Call site 2: `generate` command inline `run_advisor_pipeline` (~960), not via helper."""
        from datetime import datetime, timezone

        from click.testing import CliRunner

        from chaosgen.cli import main
        from chaosgen.schemas.discovery import ArchitectureType

        def boom(*_a: Any, **_k: Any) -> None:
            raise MissingAPIKeyError("openai", "OPENAI_API_KEY")

        window = MagicMock()
        window.start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        window.end = datetime(2026, 1, 2, tzinfo=timezone.utc)
        window.lookback_hours = 24.0

        arch = MagicMock()
        arch.type = ArchitectureType.MICROSERVICES
        discovery = MagicMock()
        discovery.architecture = arch

        monkeypatch.setattr(
            "chaosgen.config.settings.load_settings",
            lambda *a, **k: ChaosGenSettings(llm_provider="openai"),
        )
        monkeypatch.setattr(
            "chaosgen.discovery.resolve_discovery_report",
            lambda **_k: discovery,
        )
        monkeypatch.setattr(
            "chaosgen.advisor.context_builder.ContextBuilder",
            lambda *_a, **_k: MagicMock(build=lambda: MagicMock()),
        )
        monkeypatch.setattr(
            "chaosgen.ingestion.window.resolve_collection_window",
            lambda **_k: window,
        )
        monkeypatch.setattr(
            "chaosgen.ingestion.telemetry_factory.build_telemetry_collector",
            lambda _s: MagicMock(collect_baseline=lambda **_k: MagicMock()),
        )
        monkeypatch.setattr(
            "chaosgen.ingestion.analysis.analyze_dataset",
            lambda *_a, **_k: ([MagicMock()], [MagicMock()], None),
        )
        monkeypatch.setattr(
            "chaosgen.advisor.pipeline.run_advisor_pipeline",
            boom,
        )

        result = CliRunner().invoke(main, ["generate", "--provider", "openai", "--hours", "1"])
        assert result.exit_code != 0
        assert "traceback" not in (result.output or "").lower()
        combined = f"{result.output}\n{result.exception}".lower()
        assert "openai" in combined or "api" in combined or "key" in combined
