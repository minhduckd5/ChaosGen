"""MS-SSH transport-verify: Paramiko module — reachability + preview, no live chaos."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from chaosgen.modules.ssh_host import (
    PRIVILEGE_NOTICE,
    SshHostModule,
    build_preview_commands,
)


class TestBuildPreviewCommands:
    def test_stress_ng_self_terminating(self):
        rows = build_preview_commands("stress_ng", duration="10s")
        assert len(rows) == 1
        assert "stress-ng" in rows[0]["command"]
        assert "--timeout" in rows[0]["command"]
        assert rows[0]["rollback_command"] is None

    def test_tc_netem_has_delete_rollback(self):
        rows = build_preview_commands("tc_netem", iface="ens18", delay_ms=50)
        assert "tc qdisc add" in rows[0]["command"]
        assert "ens18" in rows[0]["command"]
        assert rows[0]["rollback_command"] is not None
        assert "tc qdisc del" in rows[0]["rollback_command"]
        assert "ens18" in rows[0]["rollback_command"]

    def test_systemd_stop_requires_unit_and_start_rollback(self):
        rows = build_preview_commands("systemd_stop", unit="nginx.service")
        assert "systemctl stop" in rows[0]["command"]
        assert "nginx.service" in rows[0]["command"]
        assert "systemctl start" in rows[0]["rollback_command"]
        assert "nginx.service" in rows[0]["rollback_command"]

    def test_systemd_empty_unit_rejected(self):
        with pytest.raises(ValueError, match="unit"):
            build_preview_commands("systemd_stop", unit="")

    def test_unknown_action_rejected(self):
        with pytest.raises(ValueError, match="unsupported"):
            build_preview_commands("free_pid_kill")


class TestSshHostModuleVerify:
    def test_verify_requires_host(self):
        mod = SshHostModule({})
        out = mod.execute("verify", {})
        assert out["success"] is False
        assert out["executed"] is False
        assert PRIVILEGE_NOTICE in out["privilege_notice"]

    def test_verify_reachable_runs_true_only(self):
        stdout = MagicMock()
        stdout.channel.recv_exit_status.return_value = 0
        stdout.read.return_value = b""
        stderr = MagicMock()
        stderr.read.return_value = b""
        client = MagicMock()
        client.exec_command.return_value = (MagicMock(), stdout, stderr)

        with patch.object(SshHostModule, "_connect_client", return_value=client):
            mod = SshHostModule({"host": "10.0.0.50", "user": "root", "port": 22})
            out = mod.execute("verify", {})

        assert out["success"] is True
        assert out["reachable"] is True
        assert out["executed"] is False
        client.exec_command.assert_called_once()
        args, kwargs = client.exec_command.call_args
        assert args[0] == "true"
        assert "stress-ng" not in str(args)
        assert "tc " not in str(args)
        client.close.assert_called()

    def test_verify_connect_failure(self):
        with patch.object(
            SshHostModule, "_connect_client", side_effect=OSError("timed out")
        ):
            mod = SshHostModule({"host": "10.0.0.99"})
            out = mod.execute("verify", {})
        assert out["success"] is False
        assert out["reachable"] is False
        assert out["executed"] is False
        assert "timed out" in out["error"]


class TestSshHostModulePreview:
    def test_preview_does_not_open_ssh(self):
        with patch.object(SshHostModule, "_connect_client") as connect:
            mod = SshHostModule({"host": "10.0.0.50"})
            out = mod.execute("preview", {"action_type": "tc_netem", "iface": "eth0"})
        connect.assert_not_called()
        assert out["success"] is True
        assert out["executed"] is False
        assert out["commands"][0]["rollback_command"]

    def test_live_actions_now_enabled_but_require_privilege(self):
        mod = SshHostModule({"host": "10.0.0.50"})
        # Without mock connect, live fails closed on privilege/connect — not a silent local process.
        out = mod.execute("live", {"action_type": "stress_ng", "duration": "5s"})
        assert out["executed"] is False or out.get("privilege_ok") is False or out["success"] is False

    def test_status_declares_ledger_slice(self):
        mod = SshHostModule({"host": "10.0.0.50", "user": "root"})
        st = mod.get_status()
        assert st["live_enabled"] is True
        assert st["slice"] == "ms-ssh-ledger-rollback"
        assert "passwordless" in st["privilege_notice"].lower()
        assert st["ledger_persistence"] == "in_memory_session_only"
