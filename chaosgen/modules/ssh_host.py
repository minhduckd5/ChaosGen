"""
SSH host-level chaos (MS-SSH Phase A).

Slice 1: Paramiko verify (connectivity) + preview.
Slice 2: injection-safe command build, privilege probe, live faults,
in-memory rollback ledger, HALT cleanup, audit ``ssh_host_action``.

Honesty: never CTK local process provider. Live requires privilege probe first.
"""

from __future__ import annotations

import json
import logging
import re
import shlex
import uuid
from pathlib import Path
from typing import Any

from chaosgen.modules.base import BaseChaosModule

logger = logging.getLogger(__name__)

PRIVILEGE_NOTICE = (
    "Target Host requires passwordless root/sudo (NOPASSWD or root SSH login). "
    "v1 does not prompt for sudo password over SSH (no sudo -S)."
)

_DEFAULT_TIMEOUT_S = 15

# Allowlists — reject metacharacters before shlex.quote (defense in depth).
_RE_DURATION = re.compile(r"^[0-9]+[smh]?$")
_RE_IFACE = re.compile(r"^[A-Za-z][A-Za-z0-9._-]{0,31}$")
_RE_UNIT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9@._\\-]{0,127}$")
_SHELL_META = re.compile(r"[;|&$`<>(){}\[\]\\'\"\n\r\t ]")

# Target Host self-heal units — stopping them severs SSH and/or rollback path.
# Scope: Target Host only (ChaosGen control-host services are out of scope).
# polkit/sudo not blocked in v1 — note: stopping polkit can break later sudo -n
# probes without full lockout; expand blocklist if demo hits that failure mode.
_UNIT_SUFFIXES = (".service", ".socket", ".target", ".timer", ".path", ".mount")
_BLOCKED_UNIT_EXACT = frozenset(
    {
        "ssh",
        "sshd",
        "networkmanager",
        "systemd-networkd",
        "systemd-journald",
        "networking",
        "network",
    }
)
_BLOCKED_UNIT_PREFIXES = ("network",)  # network*


def _unit_basename(unit: str) -> str:
    """Lowercase unit name without common systemd type suffix."""
    base = unit.strip().lower()
    for suffix in _UNIT_SUFFIXES:
        if base.endswith(suffix):
            return base[: -len(suffix)]
    return base


def _reject_self_heal_unit(unit: str) -> None:
    base = _unit_basename(unit)
    if base in _BLOCKED_UNIT_EXACT or any(
        base.startswith(p) for p in _BLOCKED_UNIT_PREFIXES
    ):
        raise ValueError(
            f"forbidden self-heal unit={unit!r}: blocked on Target Host "
            "(stopping it severs SSH/network/journal recovery path)"
        )


def _reject_shell_meta(label: str, value: str) -> None:
    if _SHELL_META.search(value):
        raise ValueError(f"invalid {label}: shell metacharacters rejected")


def validate_duration(duration: str) -> str:
    d = (duration or "").strip()
    if not _RE_DURATION.fullmatch(d):
        raise ValueError(f"invalid duration={duration!r}; expected e.g. 30s")
    _reject_shell_meta("duration", d)
    return d


def validate_iface(iface: str) -> str:
    i = (iface or "").strip()
    if not _RE_IFACE.fullmatch(i):
        raise ValueError(f"invalid iface={iface!r}")
    _reject_shell_meta("iface", i)
    return i


def validate_unit(unit: str) -> str:
    u = (unit or "").strip()
    if not u:
        raise ValueError("systemd unit name required (no free PID kill in v1)")
    if not _RE_UNIT.fullmatch(u):
        raise ValueError(f"invalid systemd unit={unit!r}")
    _reject_shell_meta("unit", u)
    # MODIFIED: Target Host self-heal blocklist (pre Proxmox evidence gate)
    _reject_self_heal_unit(u)
    return u


def build_preview_commands(
    action_type: str,
    *,
    duration: str = "30s",
    iface: str = "eth0",
    delay_ms: int = 100,
    unit: str = "nginx.service",
) -> list[dict[str, Any]]:
    """
    Build preview/live command rows with allowlist + shlex.quote.

    Each row: ``{command, purpose, rollback_command|None, notes}``.
    """
    at = (action_type or "").strip().lower()
    if at in ("stress", "stress_ng", "cpu", "resource_exhaustion"):
        d = validate_duration(duration)
        cmd = f"stress-ng --cpu 1 --timeout {shlex.quote(d)}"
        return [
            {
                "command": cmd,
                "purpose": "cpu_stress",
                "rollback_command": None,
                "notes": "self-terminating via --timeout; no ledger inverse required",
            }
        ]
    if at in ("tc_netem", "netem", "network_latency"):
        i = validate_iface(iface)
        ms = int(delay_ms)
        if ms < 0 or ms > 600_000:
            raise ValueError("delay_ms out of range")
        qi = shlex.quote(i)
        add = f"tc qdisc add dev {qi} root netem delay {ms}ms"
        delete = f"tc qdisc del dev {qi} root"
        return [
            {
                "command": add,
                "purpose": "network_latency",
                "rollback_command": delete,
                "notes": "requires CAP_NET_ADMIN (root/sudo)",
            }
        ]
    if at in ("systemd_stop", "systemd_unit", "kill_service"):
        u = validate_unit(unit)
        qu = shlex.quote(u)
        return [
            {
                "command": f"systemctl stop {qu}",
                "purpose": "systemd_stop",
                "rollback_command": f"systemctl start {qu}",
                "notes": "named systemd unit only; no free PID kill",
            }
        ]
    raise ValueError(
        f"unsupported preview action_type={action_type!r}; "
        "allowed: stress_ng | tc_netem | systemd_stop"
    )


def _notes_payload(**fields: Any) -> str:
    return json.dumps(fields, sort_keys=True)


class SshHostModule(BaseChaosModule):
    """SSH transport, verify, privilege probe, live faults, in-memory ledger."""

    def __init__(self, config: dict[str, Any] | None = None):
        super().__init__(config)
        self.host = str(self.config.get("host") or "").strip()
        self.user = (self.config.get("user") or None) or None
        if self.user is not None:
            self.user = str(self.user).strip() or None
        self.port = int(self.config.get("port") or 22)
        identity = self.config.get("identity_file")
        self.identity_file = (
            str(Path(identity).expanduser().resolve()) if identity else None
        )
        self.timeout_s = float(self.config.get("timeout_s") or _DEFAULT_TIMEOUT_S)
        self.last_verify: dict[str, Any] | None = None
        self.last_privilege: dict[str, Any] | None = None
        # In-memory ledger (v1 known limit — not crash-durable).
        self._ledger: list[dict[str, Any]] = []
        self._audit_store = self.config.get("audit_store")
        self._audit_actor = (self.config.get("audit_actor") or "").strip() or None

    def validate_config(self) -> bool:
        return bool(self.host)

    def get_available_actions(self) -> list[str]:
        return [
            "verify",
            "verify_privilege",
            "preview",
            "live",
            "halt",
            "ledger_status",
        ]

    def get_status(self) -> dict[str, Any]:
        return {
            "module": "ssh_host",
            "host": self.host or None,
            "user": self.user,
            "port": self.port,
            "identity_file_set": bool(self.identity_file),
            "privilege_notice": PRIVILEGE_NOTICE,
            "live_enabled": True,
            "slice": "ms-ssh-ledger-rollback",
            "last_verify": self.last_verify,
            "last_privilege": self.last_privilege,
            "ledger_entries": len(self._ledger),
            "ledger_persistence": "in_memory_session_only",
        }

    def execute(self, action: str, params: dict[str, Any]) -> dict[str, Any]:
        action = (action or "").strip().lower()
        if action == "verify":
            return self._verify(params)
        if action in ("verify_privilege", "privilege"):
            return self._verify_privilege(params)
        if action == "preview":
            return self._preview(params)
        if action in ("live", "run", "execute", "inject"):
            return self._live(params)
        if action in ("halt", "rollback_ledger"):
            return self._halt(params)
        if action == "ledger_status":
            return {
                "success": True,
                "module": "ssh_host",
                "action": "ledger_status",
                "executed": False,
                "host": self.host or None,
                "entries": list(self._ledger),
                "ledger_persistence": "in_memory_session_only",
            }
        return {
            "success": False,
            "module": "ssh_host",
            "action": action,
            "error": f"Unknown action: {action}",
            "executed": False,
        }

    def _connect_client(self):
        import paramiko

        if not self.host:
            raise ValueError("host is required")
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        connect_kwargs: dict[str, Any] = {
            "hostname": self.host,
            "port": self.port,
            "timeout": self.timeout_s,
            "allow_agent": True,
            "look_for_keys": True,
        }
        if self.user:
            connect_kwargs["username"] = self.user
        if self.identity_file:
            connect_kwargs["key_filename"] = self.identity_file
        client.connect(**connect_kwargs)
        return client

    def _apply_host_override(self, params: dict[str, Any]) -> None:
        host = str(params.get("host") or self.host).strip()
        if host:
            self.host = host

    def _remote_exec(self, client: Any, command: str) -> tuple[int, str, str]:
        _stdin, stdout, stderr = client.exec_command(command, timeout=self.timeout_s)
        code = stdout.channel.recv_exit_status()
        out = (stdout.read() or b"").decode("utf-8", errors="replace")
        err = (stderr.read() or b"").decode("utf-8", errors="replace")
        return code, out, err

    def _emit_audit(
        self,
        *,
        host: str | None,
        action_type: str,
        command_preview: str,
        executed: bool,
        rollback_status: str,
        outcome: str | None = None,
    ) -> None:
        if self._audit_store is None:
            return
        actor = self._audit_actor
        if not actor:
            logger.warning("ssh_host_action skipped: no audit_actor configured")
            return
        try:
            from chaosgen.storage.audit import TargetClusterContext

            notes = _notes_payload(
                host=host,
                action_type=action_type,
                command_preview=command_preview,
                executed=executed,
                rollback_status=rollback_status,
            )
            self._audit_store.emit(
                event_type="ssh_host_action",
                path_used="module_direct",
                actor=actor,
                outcome=outcome,  # type: ignore[arg-type]
                notes=notes,
                target_cluster_context=TargetClusterContext(
                    environment_hint=f"ssh:{host}" if host else None
                ),
            )
        except Exception as exc:
            logger.warning("ssh_host_action audit emit failed: %s", exc)

    def _verify(self, params: dict[str, Any]) -> dict[str, Any]:
        """Connectivity only — does not prove sudo/root."""
        self._apply_host_override(params)
        if not self.validate_config():
            return {
                "success": False,
                "module": "ssh_host",
                "action": "verify",
                "executed": False,
                "error": "host is required",
                "privilege_notice": PRIVILEGE_NOTICE,
                "privilege_ok": False,
                "reachable": False,
            }

        try:
            client = self._connect_client()
        except Exception as exc:
            result = {
                "success": False,
                "module": "ssh_host",
                "action": "verify",
                "executed": False,
                "host": self.host,
                "reachable": False,
                "privilege_ok": False,
                "error": str(exc),
                "privilege_notice": PRIVILEGE_NOTICE,
                "message": "connectivity failed — not ready for live",
            }
            self.last_verify = result
            return result

        try:
            code, out, err = self._remote_exec(client, "true")
            ok = code == 0
            result = {
                "success": ok,
                "module": "ssh_host",
                "action": "verify",
                "executed": False,
                "host": self.host,
                "reachable": ok,
                "privilege_ok": False,
                "exit_status": code,
                "stdout": out.strip(),
                "stderr": err.strip(),
                "privilege_notice": PRIVILEGE_NOTICE,
                "message": (
                    "SSH reachable (connectivity only) — run verify_privilege before live"
                    if ok
                    else "SSH connected but probe command failed"
                ),
            }
        except Exception as exc:
            result = {
                "success": False,
                "module": "ssh_host",
                "action": "verify",
                "executed": False,
                "host": self.host,
                "reachable": False,
                "privilege_ok": False,
                "error": str(exc),
                "privilege_notice": PRIVILEGE_NOTICE,
            }
        finally:
            try:
                client.close()
            except Exception:
                pass

        self.last_verify = result
        return result

    def _verify_privilege(self, params: dict[str, Any]) -> dict[str, Any]:
        """Fail-closed privilege probe: ``sudo -n true`` (or root equivalent)."""
        self._apply_host_override(params)
        if not self.validate_config():
            return {
                "success": False,
                "module": "ssh_host",
                "action": "verify_privilege",
                "executed": False,
                "error": "host is required",
                "privilege_ok": False,
                "privilege_notice": PRIVILEGE_NOTICE,
            }

        try:
            client = self._connect_client()
        except Exception as exc:
            result = {
                "success": False,
                "module": "ssh_host",
                "action": "verify_privilege",
                "executed": False,
                "host": self.host,
                "reachable": False,
                "privilege_ok": False,
                "error": str(exc),
                "privilege_notice": PRIVILEGE_NOTICE,
            }
            self.last_privilege = result
            return result

        try:
            # Connectivity first
            c_code, _, _ = self._remote_exec(client, "true")
            if c_code != 0:
                result = {
                    "success": False,
                    "module": "ssh_host",
                    "action": "verify_privilege",
                    "executed": False,
                    "host": self.host,
                    "reachable": False,
                    "privilege_ok": False,
                    "error": "connectivity probe failed",
                    "privilege_notice": PRIVILEGE_NOTICE,
                }
            else:
                # Root session: id -u == 0 counts; else require sudo -n true
                id_code, id_out, _ = self._remote_exec(client, "id -u")
                is_root = id_code == 0 and id_out.strip() == "0"
                if is_root:
                    priv_ok = True
                    probe = "id -u (root)"
                else:
                    s_code, _, s_err = self._remote_exec(client, "sudo -n true")
                    priv_ok = s_code == 0
                    probe = "sudo -n true"
                    if not priv_ok:
                        result = {
                            "success": False,
                            "module": "ssh_host",
                            "action": "verify_privilege",
                            "executed": False,
                            "host": self.host,
                            "reachable": True,
                            "privilege_ok": False,
                            "error": s_err.strip() or "sudo -n true failed",
                            "privilege_notice": PRIVILEGE_NOTICE,
                            "message": "reachable but missing passwordless sudo — live blocked",
                            "probe": probe,
                        }
                        self.last_privilege = result
                        self._emit_audit(
                            host=self.host,
                            action_type="verify_privilege",
                            command_preview=probe,
                            executed=False,
                            rollback_status="n/a",
                            outcome="blocked",
                        )
                        return result

                result = {
                    "success": True,
                    "module": "ssh_host",
                    "action": "verify_privilege",
                    "executed": False,
                    "host": self.host,
                    "reachable": True,
                    "privilege_ok": True,
                    "privilege_notice": PRIVILEGE_NOTICE,
                    "message": "privilege OK — live allowed for this session",
                    "probe": probe,
                }
        except Exception as exc:
            result = {
                "success": False,
                "module": "ssh_host",
                "action": "verify_privilege",
                "executed": False,
                "host": self.host,
                "reachable": False,
                "privilege_ok": False,
                "error": str(exc),
                "privilege_notice": PRIVILEGE_NOTICE,
            }
        finally:
            try:
                client.close()
            except Exception:
                pass

        self.last_privilege = result
        self._emit_audit(
            host=self.host,
            action_type="verify_privilege",
            command_preview=str(result.get("probe") or "verify_privilege"),
            executed=False,
            rollback_status="n/a",
            outcome="success" if result.get("success") else "blocked",
        )
        return result

    def _preview(self, params: dict[str, Any]) -> dict[str, Any]:
        action_type = str(params.get("action_type") or params.get("fault") or "")
        try:
            rows = build_preview_commands(
                action_type,
                duration=str(params.get("duration") or "30s"),
                iface=str(params.get("iface") or "eth0"),
                delay_ms=int(params.get("delay_ms") or 100),
                unit=str(params.get("unit") or params.get("systemd_unit") or ""),
            )
        except ValueError as exc:
            return {
                "success": False,
                "module": "ssh_host",
                "action": "preview",
                "executed": False,
                "host": self.host or None,
                "error": str(exc),
                "privilege_notice": PRIVILEGE_NOTICE,
            }

        return {
            "success": True,
            "module": "ssh_host",
            "action": "preview",
            "executed": False,
            "host": self.host or None,
            "action_type": action_type,
            "commands": rows,
            "privilege_notice": PRIVILEGE_NOTICE,
            "message": "preview only — no SSH exec of chaos commands",
        }

    def _live(self, params: dict[str, Any]) -> dict[str, Any]:
        self._apply_host_override(params)
        if not self.validate_config():
            return {
                "success": False,
                "module": "ssh_host",
                "action": "live",
                "executed": False,
                "error": "host is required",
                "rollback_status": "n/a",
            }

        # Fail-closed: privilege probe must have succeeded this session
        # (or force_privilege_check runs inline).
        force = bool(params.get("force_privilege_check", True))
        if force or not (self.last_privilege and self.last_privilege.get("privilege_ok")):
            priv = self._verify_privilege(params)
            if not priv.get("privilege_ok"):
                return {
                    "success": False,
                    "module": "ssh_host",
                    "action": "live",
                    "executed": False,
                    "host": self.host,
                    "error": priv.get("error") or "privilege probe failed — live blocked",
                    "privilege_ok": False,
                    "rollback_status": "n/a",
                    "privilege_notice": PRIVILEGE_NOTICE,
                }

        action_type = str(params.get("action_type") or params.get("fault") or "")
        try:
            rows = build_preview_commands(
                action_type,
                duration=str(params.get("duration") or "30s"),
                iface=str(params.get("iface") or "eth0"),
                delay_ms=int(params.get("delay_ms") or 100),
                unit=str(params.get("unit") or params.get("systemd_unit") or ""),
            )
        except ValueError as exc:
            return {
                "success": False,
                "module": "ssh_host",
                "action": "live",
                "executed": False,
                "host": self.host,
                "error": str(exc),
                "rollback_status": "n/a",
            }

        try:
            client = self._connect_client()
        except Exception as exc:
            return {
                "success": False,
                "module": "ssh_host",
                "action": "live",
                "executed": False,
                "host": self.host,
                "error": str(exc),
                "rollback_status": "n/a",
            }

        results: list[dict[str, Any]] = []
        try:
            for row in rows:
                cmd = row["command"]
                code, out, err = self._remote_exec(client, cmd)
                ok = code == 0
                entry = {
                    "id": str(uuid.uuid4()),
                    "host": self.host,
                    "action_type": action_type,
                    "command": cmd,
                    "rollback_command": row.get("rollback_command"),
                    "exit_status": code,
                    "success": ok,
                }
                if ok and row.get("rollback_command"):
                    self._ledger.append(entry)
                results.append({**entry, "stdout": out.strip(), "stderr": err.strip()})
                self._emit_audit(
                    host=self.host,
                    action_type=action_type,
                    command_preview=cmd,
                    executed=True,
                    rollback_status="n/a",
                    outcome="success" if ok else "failure",
                )
                if not ok:
                    return {
                        "success": False,
                        "module": "ssh_host",
                        "action": "live",
                        "executed": True,
                        "host": self.host,
                        "action_type": action_type,
                        "results": results,
                        "rollback_status": "n/a",
                        "error": err.strip() or f"exit {code}",
                    }
        finally:
            try:
                client.close()
            except Exception:
                pass

        return {
            "success": True,
            "module": "ssh_host",
            "action": "live",
            "executed": True,
            "host": self.host,
            "action_type": action_type,
            "results": results,
            "ledger_entries": len(self._ledger),
            "rollback_status": "n/a",
            "ledger_persistence": "in_memory_session_only",
        }

    def _halt(self, params: dict[str, Any]) -> dict[str, Any]:
        """Attempt inverse ops for ledger entries (newest first)."""
        self._apply_host_override(params)
        if not self._ledger:
            return {
                "success": True,
                "module": "ssh_host",
                "action": "halt",
                "executed": False,
                "host": self.host or None,
                "rollback_status": "ok",
                "message": "ledger empty",
                "cleaned": [],
            }

        if not self.validate_config():
            return {
                "success": False,
                "module": "ssh_host",
                "action": "halt",
                "executed": False,
                "error": "host is required for HALT cleanup",
                "rollback_status": "failed",
            }

        try:
            client = self._connect_client()
        except Exception as exc:
            return {
                "success": False,
                "module": "ssh_host",
                "action": "halt",
                "executed": False,
                "host": self.host,
                "error": str(exc),
                "rollback_status": "failed",
                "message": "cannot connect for HALT — manual VM cleanup required",
            }

        cleaned: list[dict[str, Any]] = []
        failures = 0
        try:
            for entry in reversed(list(self._ledger)):
                rb = entry.get("rollback_command")
                if not rb:
                    cleaned.append({**entry, "rollback_status": "n/a"})
                    continue
                code, out, err = self._remote_exec(client, rb)
                ok = code == 0
                if not ok:
                    failures += 1
                status = "ok" if ok else "failed"
                cleaned.append(
                    {
                        "id": entry.get("id"),
                        "command": rb,
                        "rollback_status": status,
                        "exit_status": code,
                        "stderr": err.strip(),
                    }
                )
                self._emit_audit(
                    host=self.host,
                    action_type="halt_rollback",
                    command_preview=rb,
                    executed=True,
                    rollback_status=status,
                    outcome="success" if ok else "failure",
                )
        finally:
            try:
                client.close()
            except Exception:
                pass

        if failures == 0:
            agg = "ok"
            self._ledger.clear()
        elif failures == len(cleaned):
            agg = "failed"
        else:
            agg = "partial"
            # Remove only successfully rolled-back entries
            failed_ids = {c["id"] for c in cleaned if c.get("rollback_status") == "failed"}
            self._ledger = [e for e in self._ledger if e.get("id") in failed_ids]

        return {
            "success": failures == 0,
            "module": "ssh_host",
            "action": "halt",
            "executed": True,
            "host": self.host,
            "rollback_status": agg,
            "cleaned": cleaned,
            "ledger_remaining": len(self._ledger),
            "ledger_persistence": "in_memory_session_only",
        }
