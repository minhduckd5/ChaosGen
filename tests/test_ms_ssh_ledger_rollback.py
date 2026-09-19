"""MS-SSH ledger-rollback: injection harden, privilege probe, live, halt, audit."""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest

from chaosgen.modules.ssh_host import (
    SshHostModule,
    build_preview_commands,
    validate_unit,
)
from chaosgen.storage.audit import AuditStore


class TestInjectionHardening:
    def test_unit_with_semicolon_rejected(self):
        with pytest.raises(ValueError, match="invalid"):
            validate_unit("nginx; rm -rf /")

    def test_preview_rejects_injection_unit(self):
        with pytest.raises(ValueError):
            build_preview_commands("systemd_stop", unit="nginx; rm -rf /")

    def test_preview_quotes_safe_unit(self):
        rows = build_preview_commands("systemd_stop", unit="nginx.service")
        assert "systemctl stop" in rows[0]["command"]
        assert "nginx.service" in rows[0]["command"]
        # shlex.quote wraps the token
        assert "nginx; rm" not in rows[0]["command"]

    def test_iface_injection_rejected(self):
        with pytest.raises(ValueError):
            build_preview_commands("tc_netem", iface="eth0; reboot")


class TestSelfHealUnitBlocklist:
    """Target Host self-heal units — stopping them severs SSH/rollback path."""

    @pytest.mark.parametrize(
        "unit",
        [
            "sshd",
            "sshd.service",
            "ssh.service",
            "sshd.socket",
            "NetworkManager.service",
            "network.service",
            "networking.service",
            "systemd-networkd.service",
            "systemd-journald.service",
        ],
    )
    def test_blocked_self_heal_units_rejected(self, unit):
        with pytest.raises(ValueError, match="blocked|self-heal|forbidden"):
            validate_unit(unit)

    def test_preview_rejects_blocked_sshd(self):
        with pytest.raises(ValueError, match="blocked|self-heal|forbidden"):
            build_preview_commands("systemd_stop", unit="sshd.service")

    def test_demo_workload_unit_still_allowed(self):
        assert validate_unit("nginx.service") == "nginx.service"


class TestPrivilegeAndLive:
    def _client_scripted(self, responses: list[tuple[int, bytes, bytes]]):
        """Each exec_command pops (exit, stdout, stderr)."""
        queue = list(responses)

        def exec_command(cmd, timeout=None):
            code, out, err = queue.pop(0)
            stdout = MagicMock()
            stdout.channel.recv_exit_status.return_value = code
            stdout.read.return_value = out
            stderr = MagicMock()
            stderr.read.return_value = err
            return MagicMock(), stdout, stderr

        client = MagicMock()
        client.exec_command.side_effect = exec_command
        return client

    def test_verify_privilege_fail_closed_without_sudo(self):
        client = self._client_scripted(
            [
                (0, b"", b""),  # true
                (0, b"1000\n", b""),  # id -u non-root
                (1, b"", b"sudo: a password is required"),  # sudo -n true
            ]
        )
        with patch.object(SshHostModule, "_connect_client", return_value=client):
            mod = SshHostModule({"host": "10.0.0.50", "user": "deploy"})
            out = mod.execute("verify_privilege", {})
        assert out["success"] is False
        assert out["reachable"] is True
        assert out["privilege_ok"] is False

    def test_live_blocked_when_privilege_fails(self):
        client = self._client_scripted(
            [
                (0, b"", b""),
                (0, b"1000\n", b""),
                (1, b"", b"no sudo"),
            ]
        )
        with patch.object(SshHostModule, "_connect_client", return_value=client):
            mod = SshHostModule({"host": "10.0.0.50"})
            out = mod.execute("live", {"action_type": "stress_ng", "duration": "5s"})
        assert out["success"] is False
        assert out["executed"] is False
        assert out["privilege_ok"] is False

    def test_live_stress_and_ledger_skip_self_terminating(self):
        # privilege: true, id -u root; live: stress-ng
        client = self._client_scripted(
            [
                (0, b"", b""),
                (0, b"0\n", b""),
                (0, b"", b""),
            ]
        )
        with patch.object(SshHostModule, "_connect_client", return_value=client):
            mod = SshHostModule({"host": "10.0.0.50", "user": "root"})
            out = mod.execute("live", {"action_type": "stress_ng", "duration": "5s"})
        assert out["success"] is True
        assert out["executed"] is True
        assert out["ledger_entries"] == 0  # no rollback_command

    def test_live_tc_then_halt_clears_ledger(self):
        client = self._client_scripted(
            [
                (0, b"", b""),  # privilege true
                (0, b"0\n", b""),  # root
                (0, b"", b""),  # tc add
                (0, b"", b""),  # tc del on halt
            ]
        )
        with patch.object(SshHostModule, "_connect_client", return_value=client):
            mod = SshHostModule({"host": "10.0.0.50", "user": "root"})
            live = mod.execute(
                "live", {"action_type": "tc_netem", "iface": "eth0", "delay_ms": 20}
            )
            assert live["success"] is True
            assert live["ledger_entries"] == 1
            halt = mod.execute("halt", {})
        assert halt["rollback_status"] == "ok"
        assert halt["ledger_remaining"] == 0

    def test_halt_mixed_rollback_surfaces_partial(self):
        """Plan lock: incompleteness must surface as rollback_status=partial."""
        client = self._client_scripted(
            [
                (0, b"", b""),  # first rollback ok
                (1, b"", b"device busy"),  # second rollback failed
            ]
        )
        with patch.object(SshHostModule, "_connect_client", return_value=client):
            mod = SshHostModule({"host": "10.0.0.50", "user": "root"})
            mod._ledger = [
                {
                    "id": "a1",
                    "command": "tc qdisc add dev eth0 root netem delay 10ms",
                    "rollback_command": "tc qdisc del dev eth0 root",
                },
                {
                    "id": "a2",
                    "command": "systemctl stop nginx.service",
                    "rollback_command": "systemctl start nginx.service",
                },
            ]
            halt = mod.execute("halt", {})
        assert halt["rollback_status"] == "partial"
        assert halt["success"] is False
        assert halt["ledger_remaining"] == 1
        statuses = [c["rollback_status"] for c in halt["cleaned"]]
        assert statuses == ["ok", "failed"]

    def test_audit_ssh_host_action_on_live(self, tmp_path):
        store = AuditStore(tmp_path / "audit_events.jsonl")
        client = self._client_scripted(
            [
                (0, b"", b""),
                (0, b"0\n", b""),
                (0, b"", b""),
            ]
        )
        with patch.object(SshHostModule, "_connect_client", return_value=client):
            mod = SshHostModule(
                {
                    "host": "10.0.0.50",
                    "user": "root",
                    "audit_store": store,
                    "audit_actor": "sre-test",
                }
            )
            mod.execute("live", {"action_type": "stress_ng", "duration": "5s"})
        events = store.read_events()
        types = [e.event_type for e in events]
        assert "ssh_host_action" in types
        host_ev = [e for e in events if e.event_type == "ssh_host_action"][-1]
        payload = json.loads(host_ev.notes or "{}")
        assert payload["host"] == "10.0.0.50"
        assert payload["executed"] is True
        assert "command_preview" in payload
        assert payload["rollback_status"] == "n/a"
