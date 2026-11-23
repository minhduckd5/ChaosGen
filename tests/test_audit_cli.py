"""CLI surfaces of the audit trail: operator identity (A8) and A4 path override."""

from __future__ import annotations

from pathlib import Path

from click.testing import CliRunner

from chaosgen.cli import _resolve_audit_actor_cli, main
from chaosgen.config.settings import load_settings


def _settings_file(tmp_path: Path) -> Path:
    path = tmp_path / "settings.yaml"
    path.write_text("llm_provider: ollama\n", encoding="utf-8")
    return path


class TestConfigSetOperator:
    def test_persists_operator_name(self, tmp_path: Path, monkeypatch):
        settings_file = tmp_path / "settings.yaml"
        monkeypatch.setattr("chaosgen.config.paths.SETTINGS_FILE", settings_file)
        monkeypatch.setattr("chaosgen.config.settings.SETTINGS_FILE", settings_file)

        result = CliRunner().invoke(main, ["config", "set-operator", " sre-anh "])

        assert result.exit_code == 0, result.output
        assert load_settings(str(settings_file)).operator_name == "sre-anh"

    def test_blank_name_rejected(self, tmp_path: Path, monkeypatch):
        settings_file = tmp_path / "settings.yaml"
        monkeypatch.setattr("chaosgen.config.settings.SETTINGS_FILE", settings_file)

        result = CliRunner().invoke(main, ["config", "set-operator", "   "])

        assert result.exit_code != 0
        assert "cannot be empty" in result.output


class TestResolveActorCli:
    def test_prompt_persists_and_returns(self, tmp_path: Path, monkeypatch):
        settings_file = _settings_file(tmp_path)
        monkeypatch.setattr("click.prompt", lambda *a, **k: "sre-anh")

        assert _resolve_audit_actor_cli(str(settings_file)) == "sre-anh"
        assert load_settings(str(settings_file)).operator_name == "sre-anh"

    def test_declined_prompt_stops_command(self, tmp_path: Path, monkeypatch):
        import click

        settings_file = _settings_file(tmp_path)
        monkeypatch.setattr("click.prompt", lambda *a, **k: "")

        try:
            _resolve_audit_actor_cli(str(settings_file))
        except click.ClickException as exc:
            assert "operator" in str(exc).lower()
        else:  # pragma: no cover - guard against silent default
            raise AssertionError("expected ClickException when actor is declined")


def _fake_orchestrator(captured):
    from chaosgen.schemas.faults import ChaosExperiment
    from chaosgen.storage.run_queue import queue_info

    class FakeOrchestrator:
        def __init__(self, config_path=None):
            self.pending_experiments = [ChaosExperiment(
                name="checkout-latency", target={"type": "service", "name": "checkout", "namespace": "default"},
                faults=[{"fault_type": "process_kill"}])]

        def set_audit_context(self, **kwargs):
            captured.update(kwargs)

        def approve_script(self, index, *, expected_scenario_id):
            captured["approved_index"] = index
            exp = self.pending_experiments[index]
            exp._queue = {**queue_info(exp), "approved_id": expected_scenario_id}
            return {"approved": True, "injected": False}

        def arm_and_run(self, index, *, expected_scenario_id):
            captured["armed_index"] = index
            return {"ran": True}

    return FakeOrchestrator


class TestRunCommandAuditContext:
    def _invoke(self, monkeypatch, args, user_input=None):
        captured = {}
        monkeypatch.setattr("chaosgen.orchestrator.ChaosOrchestrator", _fake_orchestrator(captured))
        monkeypatch.setattr("chaosgen.cli._resolve_audit_actor_cli", lambda config=None: "sre-anh")
        result = CliRunner().invoke(main, args, input=user_input)
        assert result.exit_code == 0, result.output
        return captured, result.output

    def test_approve_all_force_sets_path_override(self, monkeypatch):
        captured, _ = self._invoke(monkeypatch, ["run", "--approve-all", "--force"])
        assert captured["actor"] == "sre-anh"
        assert captured["path_used"] == "cli_approve_all_force"
        assert (captured["approved_index"], captured["armed_index"]) == (0, 0)

    def test_interactive_approval_keeps_default_path(self, monkeypatch):
        captured, _ = self._invoke(monkeypatch, ["run"], "n\n")
        assert captured["path_used"] is None
        assert "approved_index" not in captured and "armed_index" not in captured

    def test_approving_a_script_does_not_arm_it(self, monkeypatch):
        captured, output = self._invoke(monkeypatch, ["run"], "y\nn\n")
        assert captured["approved_index"] == 0 and "armed_index" not in captured
        assert "nothing is injected" in output and "Approved, not armed" in output

    def test_arming_needs_its_own_confirmation(self, monkeypatch):
        captured, _ = self._invoke(monkeypatch, ["run"], "y\ny\n")
        assert (captured["approved_index"], captured["armed_index"]) == (0, 0)
