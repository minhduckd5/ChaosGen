"""On-demand SSH tunnel from a Kubernetes Connect profile to its in-cluster Prometheus.

Password login through a jump host to the node that sees the API (paramiko), a local forward to the
Kubernetes API, then ``kubectl port-forward`` to the observer Service over that API. Nothing is started
on the remote hosts. A tunnel opens on first use, stays up while requests keep coming, and closes after
the profile's idle minutes. The login file is read only here; its contents never leave this module.
"""
from __future__ import annotations

import atexit
import ctypes
import json
import logging
import os
import select
import shlex
import signal
import socket
import socketserver
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator, Optional, Protocol
from urllib.parse import urlsplit

import yaml

from chaosgen.modules.ssh_bastion import pick_free_port, wait_for_port

logger = logging.getLogger(__name__)

CONNECT_TIMEOUT_S = 12
KEEPALIVE_S = 30
API_PORT = 6443
READY_TIMEOUT_S = 20.0
KNOWN_HOSTS = Path.home() / ".ssh" / "known_hosts"


_JOB = None  # Windows job handle; held open for the life of this process, never closed


def _windows_kill_on_close_job():
    """A job whose processes the OS kills when its last handle closes, i.e. when this process ends."""
    global _JOB
    if _JOB is None:
        from ctypes import wintypes

        class _Basic(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class _Io(ctypes.Structure):
            _fields_ = [(name, ctypes.c_uint64) for name in ("ReadOperationCount", "WriteOperationCount",
                        "OtherOperationCount", "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

        class _Extended(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", _Basic), ("IoInfo", _Io), ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            raise OSError(ctypes.get_last_error(), "CreateJobObjectW failed")
        info = _Extended()
        info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):  # extended limits
            raise OSError(ctypes.get_last_error(), "SetInformationJobObject failed")
        _JOB = (kernel32, job)
    return _JOB


_LINUX = os.name == "posix" and os.uname().sysname == "Linux"
# Loaded in the parent: the forked child of this threaded process must only make the one prctl call.
_PRCTL = ctypes.CDLL(None, use_errno=True).prctl if _LINUX else None


def _die_with_parent() -> None:  # runs in the Linux child between fork and exec
    _PRCTL(1, signal.SIGTERM)  # PR_SET_PDEATHSIG


def _spawn(cmd: list[str], stderr) -> subprocess.Popen:
    """Start a tunnel helper (ssh, kubectl) that cannot outlive this process.

    atexit alone missed force-kills: seen 2026-11-30, a killed API left ssh.exe holding 19090 and the next open
    failed with "port in use". Windows: the child joins a kill-on-close job. Linux: SIGTERM on parent death.
    """
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=stderr,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                            preexec_fn=_die_with_parent if _LINUX else None)  # noqa: PLW1509 - one async-signal-safe syscall
    handle = getattr(proc, "_handle", None)  # test stand-ins have none
    if os.name == "nt" and handle is not None:
        try:
            kernel32, job = _windows_kill_on_close_job()
            if not kernel32.AssignProcessToJobObject(job, int(handle)):
                raise OSError(ctypes.get_last_error(), "AssignProcessToJobObject failed")
        except OSError as exc:
            # The tunnel still works; only a force-kill of AIO could then leave the helper running.
            logger.warning("tunnel helper not bound to AIO's lifetime: %s", exc)
    return proc


class TunnelError(RuntimeError):
    """Readable reason a tunnel could not open. Never carries passwords or file contents."""


class TunnelConfigError(TunnelError):
    """The profile's tunnel settings are incomplete or inconsistent."""


@dataclass(frozen=True)
class TunnelConfig:
    profile_id: str
    login_file: str
    node: str
    idle_minutes: int
    kubeconfig: Optional[str]
    context: Optional[str]
    namespace: str
    service: str
    service_port: int
    local_port: int
    # More Services in the same namespace over the same SSH session: (service, service port, local port).
    extra: tuple[tuple[str, int, int], ...] = ()

    def forwards(self) -> list[tuple[str, int, int]]:
        return [(self.service, self.service_port, self.local_port), *self.extra]


def config_from_profile(saved: dict[str, Any]) -> Optional[TunnelConfig]:
    """TunnelConfig of a saved Kubernetes Connect profile, or None when its tunnel is off."""
    tunnel = saved.get("tunnel") or {}
    if not tunnel.get("enabled"):
        return None
    url = urlsplit(saved.get("prometheus_url") or "")
    if url.hostname not in ("127.0.0.1", "localhost") or not url.port:
        raise TunnelConfigError("The tunnel serves the profile's Prometheus URL. Set it to https://127.0.0.1:<port> first.")
    login_file = (tunnel.get("login_file") or "").strip()
    namespace = (tunnel.get("observer_namespace") or "").strip()
    if not login_file:
        raise TunnelConfigError("Set the SSH login file of the tunnel.")
    if not namespace:
        raise TunnelConfigError("Set the observer namespace of the tunnel.")
    extra = ()
    loki = urlsplit(saved.get("loki_url") or "")
    loki_service = (tunnel.get("loki_service", "loki-query") or "").strip()
    if loki_service and loki.port:
        if loki.hostname not in ("127.0.0.1", "localhost"):
            raise TunnelConfigError("The tunnel serves the profile's Loki URL. Set it to https://127.0.0.1:<port> or clear it.")
        if loki.port == url.port:
            raise TunnelConfigError("Prometheus and Loki URLs need different local ports.")
        extra = ((loki_service, int(tunnel.get("loki_port") or 443), int(loki.port)),)
    return TunnelConfig(
        extra=extra,
        profile_id=str(saved.get("profile_id")), login_file=login_file, node=tunnel.get("node") or "master",
        idle_minutes=int(tunnel.get("idle_minutes") or 5), kubeconfig=(saved.get("kubeconfig") or "").strip() or None,
        context=(saved.get("context") or "").strip() or None, namespace=namespace,
        service=tunnel.get("observer_service") or "prometheus-query",
        service_port=int(tunnel.get("observer_port") or 443), local_port=int(url.port),
    )


@dataclass(frozen=True)
class HostTunnelConfig:
    """OpenSSH tunnel of a Bare Metal profile: local ports -> 127.0.0.1:<port> on the profile's own host."""

    profile_id: str
    host: str
    user: Optional[str]
    port: int
    key_path: Optional[str]
    jump_hosts: tuple[str, ...]
    idle_minutes: int
    remote_port: int
    local_port: int
    # (label, port on the host, local port), e.g. Loki next to Prometheus.
    extra: tuple[tuple[str, int, int], ...] = ()

    def forwards(self) -> list[tuple[str, int, int]]:
        return [("prometheus", self.remote_port, self.local_port), *self.extra]


def _loopback_port(url: str, what: str) -> Optional[int]:
    parts = urlsplit(url or "")
    if not parts.port:
        return None
    if parts.hostname not in ("127.0.0.1", "localhost"):
        raise TunnelConfigError(f"The tunnel serves the profile's {what} URL. Set it to http://127.0.0.1:<port> first.")
    return int(parts.port)


def host_config_from_profile(saved: dict[str, Any]) -> Optional[HostTunnelConfig]:
    """HostTunnelConfig of a saved Bare Metal Connect profile, or None when its tunnel is off."""
    tunnel = saved.get("tunnel") or {}
    if not tunnel.get("enabled"):
        return None
    local = _loopback_port(saved.get("prometheus_url") or "", "Prometheus")
    if local is None:
        raise TunnelConfigError("The tunnel serves the profile's Prometheus URL. Set it to http://127.0.0.1:<port> first.")
    host = (saved.get("hostname") or "").strip()
    if not host:
        raise TunnelConfigError("Set the hostname of the profile; the tunnel logs in there.")
    extra = ()
    loki = _loopback_port(saved.get("loki_url") or "", "Loki")
    if loki is not None:
        if loki == local:
            raise TunnelConfigError("Prometheus and Loki URLs need different local ports.")
        extra = (("loki", int(tunnel.get("loki_port") or 3101), loki),)
    return HostTunnelConfig(
        profile_id=str(saved.get("profile_id")), host=host, user=(saved.get("user") or "").strip() or None,
        port=int(saved.get("port") or 22), key_path=(saved.get("key_path") or "").strip() or None,
        jump_hosts=tuple(h for h in saved.get("jump_hosts") or [] if h), idle_minutes=int(tunnel.get("idle_minutes") or 5),
        remote_port=int(tunnel.get("prometheus_port") or 9090), local_port=local, extra=extra,
    )


def _ensure_free(port: int) -> None:
    """Refuse a local port another program already serves (seen 2026-11-29: a Docker lab Prometheus on 19090)."""
    if wait_for_port("127.0.0.1", port, timeout_s=0.3):
        raise TunnelError(f"Local port {port} is already in use by another program. "
                          "Stop it or give the profile's URL another port.")


def read_login(path: str, node: str) -> tuple[dict, dict]:
    """(jump host, node) entries of the login file, checked for shape only."""
    file = Path(path).expanduser()
    if not file.is_file():
        raise TunnelConfigError("SSH login file not found.")
    try:
        data = json.loads(file.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        raise TunnelConfigError("SSH login file is not readable JSON.") from None
    if not isinstance(data, dict):
        raise TunnelConfigError("SSH login file must hold a JSON object.")
    jump, target = data.get("jump_host"), (data.get("nodes") or {}).get(node)
    for where, entry in (("jump_host", jump), (f"nodes.{node}", target)):
        if not isinstance(entry, dict) or not all(isinstance(entry.get(k), str) and entry[k] for k in ("host", "username", "password")):
            raise TunnelConfigError(f"SSH login file needs host, username and password under {where}.")
    return jump, target


def kubeconfig_tls_name(kubeconfig: Optional[str], context: Optional[str]) -> Optional[str]:
    """Name to check the API certificate against once the server is 127.0.0.1.

    Always passed explicitly: kubectl drops the kubeconfig's tls-server-name when --server is overridden.
    """
    path = Path(kubeconfig).expanduser() if kubeconfig else Path.home() / ".kube" / "config"
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        raise TunnelConfigError("Kubeconfig not readable.") from None
    name = context or data.get("current-context")
    cluster_name = next(((c.get("context") or {}).get("cluster") for c in data.get("contexts") or [] if c.get("name") == name), None)
    cluster = next(((c.get("cluster") or {}) for c in data.get("clusters") or [] if c.get("name") == cluster_name), None)
    if cluster is None:
        raise TunnelConfigError("Kubeconfig has no cluster for that context.")
    return cluster.get("tls-server-name") or urlsplit(cluster.get("server") or "").hostname


class _Parts(Protocol):
    api_port: int

    def alive(self) -> bool: ...

    def close(self) -> None: ...


def _ssh_error(exc: Exception, host: str, role: str) -> TunnelError:
    import paramiko

    if isinstance(exc, paramiko.AuthenticationException):
        return TunnelError(f"The {role} refused the login.")
    if isinstance(exc, paramiko.BadHostKeyException):
        return TunnelError(f"The {role} host key changed ({host}). Check it before trusting the new key.")
    if isinstance(exc, paramiko.SSHException) and "known_hosts" in str(exc):
        return TunnelError(f"No trusted host key for {host}. Connect once with ssh to trust it.")
    if isinstance(exc, (OSError, paramiko.SSHException)):
        return TunnelError(f"The {role} ({host}) is unreachable.")
    return TunnelError(f"SSH to the {role} failed.")


def _trusted_node_keys(hop, client, host: str) -> None:
    """Node key from the local known_hosts, else the key the jump host already trusts (never accepted blind)."""
    import paramiko

    if KNOWN_HOSTS.is_file():
        local = paramiko.HostKeys(str(KNOWN_HOSTS)).lookup(host)
        if local:
            for kind, key in local.items():
                client.get_host_keys().add(host, kind, key)
            return
    _, out, _ = hop.exec_command("ssh-keygen -F " + shlex.quote(host), timeout=CONNECT_TIMEOUT_S)
    lines = out.read().decode(errors="replace")
    if out.channel.recv_exit_status() != 0:
        raise TunnelError(f"No trusted host key for {host}. Connect once with ssh to trust it.")
    for line in lines.splitlines():
        if line and not line.startswith("#"):
            entry = paramiko.hostkeys.HostKeyEntry.from_line(line)
            if entry:
                client.get_host_keys().add(host, entry.key.get_name(), entry.key)


class _Forward:
    """127.0.0.1:<port> -> remote address, one SSH channel per accepted connection."""

    def __init__(self, transport, remote: tuple[str, int], local_port: int = 0):
        owner = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self):
                channel = None
                try:
                    channel = owner.transport.open_channel("direct-tcpip", owner.remote, self.client_address, timeout=10)
                    while True:
                        ready, _, _ = select.select([self.request, channel], [], [], 2)
                        if self.request in ready:
                            data = self.request.recv(32768)
                            if not data:
                                break
                            channel.sendall(data)
                        if channel in ready:
                            data = channel.recv(32768)
                            if not data:
                                break
                            self.request.sendall(data)
                except Exception:
                    pass
                finally:
                    if channel:
                        channel.close()

        class Server(socketserver.ThreadingTCPServer):
            daemon_threads = True
            allow_reuse_address = False

        self.transport = transport
        self.remote = remote
        self.server = Server(("127.0.0.1", local_port), Handler)
        self.port = int(self.server.server_address[1])
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class _SshParts:
    """Open SSH session, API forward and kubectl port-forward of one tunnel."""

    def __init__(self, config: TunnelConfig, kubectl: str = "kubectl"):
        import paramiko

        jump, node = read_login(config.login_file, config.node)
        tls_name = kubeconfig_tls_name(config.kubeconfig, config.context)
        self._clients: list = []
        self._forward: Optional[_Forward] = None
        self._procs: list[subprocess.Popen] = []
        self._stderr = tempfile.TemporaryFile()
        try:
            hop = paramiko.SSHClient()
            self._clients.append(hop)
            if KNOWN_HOSTS.is_file():
                hop.load_system_host_keys(str(KNOWN_HOSTS))
            hop.set_missing_host_key_policy(paramiko.RejectPolicy())
            try:
                hop.connect(jump["host"], port=int(jump.get("port") or 22), username=jump["username"],
                            password=jump["password"], allow_agent=False, look_for_keys=False,
                            timeout=CONNECT_TIMEOUT_S, banner_timeout=CONNECT_TIMEOUT_S, auth_timeout=CONNECT_TIMEOUT_S)
            except Exception as exc:
                raise _ssh_error(exc, jump["host"], "jump host") from None
            target = paramiko.SSHClient()
            self._clients.append(target)
            _trusted_node_keys(hop, target, node["host"])
            target.set_missing_host_key_policy(paramiko.RejectPolicy())
            try:
                sock = hop.get_transport().open_channel("direct-tcpip", (node["host"], int(node.get("port") or 22)),
                                                         ("127.0.0.1", 0), timeout=CONNECT_TIMEOUT_S)
                target.connect(node["host"], port=int(node.get("port") or 22), username=node["username"],
                               password=node["password"], sock=sock, allow_agent=False, look_for_keys=False,
                               timeout=CONNECT_TIMEOUT_S, banner_timeout=CONNECT_TIMEOUT_S, auth_timeout=CONNECT_TIMEOUT_S)
            except TunnelError:
                raise
            except Exception as exc:
                raise _ssh_error(exc, node["host"], "cluster node") from None
            for client in self._clients:
                client.get_transport().set_keepalive(KEEPALIVE_S)
            self._forward = _Forward(target.get_transport(), (node["host"], API_PORT))
            self.api_port = self._forward.port
            self._start_kubectl(config, kubectl, tls_name)
        except BaseException:
            self.close()
            raise

    def _start_kubectl(self, config: TunnelConfig, kubectl: str, tls_name: Optional[str]) -> None:
        base = [kubectl]
        if config.kubeconfig:
            base += ["--kubeconfig", config.kubeconfig]
        if config.context:
            base += ["--context", config.context]
        base += ["--server", f"https://127.0.0.1:{self.api_port}"]
        if tls_name:
            base += ["--tls-server-name", tls_name]
        for service, service_port, local_port in config.forwards():
            _ensure_free(local_port)
            cmd = base +["port-forward", "--address", "127.0.0.1", "-n", config.namespace,
                          f"svc/{service}", f"{local_port}:{service_port}"]
            try:
                proc = _spawn(cmd, self._stderr)
            except FileNotFoundError:
                raise TunnelError("kubectl not found on PATH.") from None
            self._procs.append(proc)
            deadline = time.monotonic() + READY_TIMEOUT_S
            while not wait_for_port("127.0.0.1", local_port, timeout_s=0.5):
                if proc.poll() is not None:
                    raise TunnelError(f"kubectl port-forward of {service} stopped: " + self._kubectl_error())
                if time.monotonic() >= deadline:
                    raise TunnelError(f"kubectl port-forward of {service} did not listen on 127.0.0.1:{local_port}.")

    def _kubectl_error(self) -> str:
        self._stderr.seek(0)
        text = self._stderr.read().decode(errors="replace").strip().splitlines()
        return (text[-1] if text else "no message")[:300]

    def alive(self) -> bool:
        return (bool(self._procs) and all(p.poll() is None for p in self._procs)
                and all(c.get_transport() is not None and c.get_transport().is_active() for c in self._clients))

    def close(self) -> None:
        for proc in self._procs:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
        self._procs = []
        if self._forward:
            self._forward.close()
            self._forward = None
        for client in reversed(self._clients):
            try:
                client.close()
            except Exception:
                pass
        self._clients = []
        self._stderr.close()


def _host_ssh_error(stderr: str) -> str:
    text = stderr.strip()
    if "REMOTE HOST IDENTIFICATION HAS CHANGED" in text:
        return "The host key changed. Check it before trusting the new key."
    if "Host key verification failed" in text:
        return "No trusted host key for the host. Connect once with ssh to trust it."
    if "Permission denied" in text:
        return "The host refused the login (check user and key path)."
    if "Could not resolve" in text or "timed out" in text or "Connection refused" in text or "unreachable" in text:
        return "The host is unreachable."
    lines = text.splitlines()
    return "ssh stopped: " + ((lines[-1] if lines else "no message")[:300])


class _HostSshParts:
    """``ssh -N -L ...`` to a Bare Metal profile's host. Host keys must already be trusted; never accepted blind."""

    api_port = 0

    def __init__(self, config: HostTunnelConfig, ssh: str = "ssh"):
        if config.key_path and not Path(config.key_path).expanduser().is_file():
            raise TunnelConfigError("SSH key file not found.")
        for _, _, local_port in config.forwards():
            _ensure_free(local_port)
        cmd = [ssh, "-N", "-p", str(config.port), "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
               "-o", "ExitOnForwardFailure=yes", "-o", f"ConnectTimeout={CONNECT_TIMEOUT_S}",
               "-o", f"ServerAliveInterval={KEEPALIVE_S}", "-o", "ServerAliveCountMax=3"]
        for _, remote_port, local_port in config.forwards():
            cmd += ["-L", f"127.0.0.1:{local_port}:127.0.0.1:{remote_port}"]
        if config.key_path:
            cmd += ["-i", str(Path(config.key_path).expanduser()), "-o", "IdentitiesOnly=yes"]
        if config.jump_hosts:
            cmd += ["-J", ",".join(config.jump_hosts)]
        cmd.append(f"{config.user}@{config.host}" if config.user else config.host)
        self._stderr = tempfile.TemporaryFile()
        try:
            self._proc = _spawn(cmd, self._stderr)
        except FileNotFoundError:
            self._stderr.close()
            raise TunnelError("ssh not found on PATH (OpenSSH client required).") from None
        try:
            deadline = time.monotonic() + READY_TIMEOUT_S
            for label, _, local_port in config.forwards():
                while not wait_for_port("127.0.0.1", local_port, timeout_s=0.5):
                    if self._proc.poll() is not None:
                        self._stderr.seek(0)
                        raise TunnelError(_host_ssh_error(self._stderr.read().decode(errors="replace")))
                    if time.monotonic() >= deadline:
                        raise TunnelError(f"ssh did not listen on 127.0.0.1:{local_port} ({label}).")
        except BaseException:
            self.close()
            raise

    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def close(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self._proc.kill()
        self._proc = None
        self._stderr.close()


def _open_parts(config) -> _Parts:
    return _HostSshParts(config) if isinstance(config, HostTunnelConfig) else _SshParts(config)


class Tunnel:
    def __init__(self, config: TunnelConfig, opener: Callable[[TunnelConfig], _Parts], clock: Callable[[], float]):
        self.config = config
        self._opener = opener
        self._clock = clock
        self._lock = threading.RLock()
        self._parts: Optional[_Parts] = None
        self.state = "idle"
        self.error: Optional[str] = None
        self.opened_at: Optional[float] = None
        self.last_used: Optional[float] = None
        self._used_mono = 0.0
        self.leases = 0

    def _check(self) -> None:
        if self._parts is not None and not self._parts.alive():
            self._parts.close()
            self._parts = None
            self.state, self.error = "failed", "The tunnel dropped. It reopens on the next use."

    def ensure(self) -> None:
        with self._lock:
            self._check()
            if self._parts is None:
                self.state, self.error = "connecting", None
                try:
                    self._parts = self._opener(self.config)
                except TunnelError as exc:
                    self.state, self.error = "failed", str(exc)
                    raise
                except ImportError as exc:
                    # Seen 2026-11-28: the API ran from a venv without paramiko and only said "could not open".
                    self.state = "failed"
                    self.error = (f"Python module '{exc.name}' is missing in the Python that runs AIO. "
                                  "Install requirements.txt into it.")
                    raise TunnelError(self.error) from None
                except Exception as exc:
                    logger.warning("tunnel %s failed to open: %s", self.config.profile_id, type(exc).__name__)
                    self.state, self.error = "failed", "The tunnel could not open."
                    raise TunnelError(self.error) from None
                self.state, self.opened_at = "up", time.time()
            self.touch()

    def touch(self) -> None:
        self.last_used, self._used_mono = time.time(), self._clock()

    @property
    def api_port(self) -> int:
        """Loopback port of the forwarded Kubernetes API while the tunnel is up; 0 when it is down or has none."""
        parts = self._parts
        return int(getattr(parts, "api_port", 0) or 0) if parts is not None else 0

    def close(self, state: str = "idle") -> None:
        with self._lock:
            if self._parts is not None:
                self._parts.close()
                self._parts = None
            self.state, self.opened_at = state, None
            if state == "idle":
                self.error = None

    def idle_expired(self) -> bool:
        with self._lock:
            return (self._parts is not None and self.leases == 0
                    and self._clock() - self._used_mono >= self.config.idle_minutes * 60)

    def status(self) -> dict[str, Any]:
        # Never waits on a tunnel that is connecting: the status poll must answer while a login is in progress.
        if self._lock.acquire(blocking=False):
            try:
                self._check()
            finally:
                self._lock.release()
        closes_in = None
        if self.state == "up" and self.leases == 0:
            closes_in = max(0, int(self.config.idle_minutes * 60 - (self._clock() - self._used_mono)))
        return {"profile_id": self.config.profile_id, "state": self.state, "error": self.error,
                "local_port": self.config.local_port, "ports": [lp for _, _, lp in self.config.forwards()],
                "opened_at": self.opened_at, "last_used": self.last_used,
                "in_use": self.leases, "closes_in_seconds": closes_in, "idle_minutes": self.config.idle_minutes}


class TunnelManager:
    """One tunnel per profile; a background reaper closes tunnels idle longer than their profile allows."""

    def __init__(self, opener: Callable[[TunnelConfig], _Parts] = _open_parts, clock: Callable[[], float] = time.monotonic,
                 reap_every_s: float = 15.0):
        self._opener = opener
        self._clock = clock
        self._reap_every_s = reap_every_s
        self._lock = threading.Lock()
        self._tunnels: dict[str, Tunnel] = {}
        self._reaper: Optional[threading.Thread] = None
        self._stop = threading.Event()

    def _get(self, config: TunnelConfig) -> Tunnel:
        with self._lock:
            tunnel = self._tunnels.get(config.profile_id)
            if tunnel is not None and tunnel.config != config:
                if tunnel.leases:
                    raise TunnelError("The tunnel settings changed while it is in use. Try again when the current request ends.")
                tunnel.close()
                tunnel = None
            if tunnel is None:
                tunnel = self._tunnels[config.profile_id] = Tunnel(config, self._opener, self._clock)
            if self._reaper is None:
                self._reaper = threading.Thread(target=self._reap_loop, name="profile-tunnel-reaper", daemon=True)
                self._reaper.start()
            return tunnel

    @contextmanager
    def lease(self, config: TunnelConfig) -> Iterator[Tunnel]:
        """Hold the tunnel open for the duration of the block; the idle timer starts when the last lease ends."""
        tunnel = self._get(config)
        with tunnel._lock:
            tunnel.ensure()
            tunnel.leases += 1
        try:
            yield tunnel
        finally:
            with tunnel._lock:
                tunnel.leases -= 1
                tunnel.touch()

    def api_route(self, config: TunnelConfig, tls_name: Optional[str]) -> Callable[[], tuple[str, Optional[str]]]:
        """Provider of the profile's Kubernetes API through its tunnel: opens or reopens it, answers the live port."""
        def provider() -> tuple[str, Optional[str]]:
            tunnel = self._get(config)
            tunnel.ensure()
            port = tunnel.api_port
            if not port:
                raise TunnelError("The tunnel has no Kubernetes API forward.")
            return f"https://127.0.0.1:{port}", tls_name

        return provider

    def open(self, config: TunnelConfig) -> dict[str, Any]:
        tunnel = self._get(config)
        tunnel.ensure()
        return tunnel.status()

    def close(self, profile_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            tunnel = self._tunnels.get(profile_id)
        if tunnel is None:
            return None
        if tunnel.leases:
            raise TunnelError("The tunnel is in use by a running request. Close it when that ends.")
        tunnel.close()
        return tunnel.status()

    def status(self, profile_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            tunnel = self._tunnels.get(profile_id)
        return tunnel.status() if tunnel else None

    def reap(self) -> None:
        with self._lock:
            tunnels = list(self._tunnels.values())
        for tunnel in tunnels:
            if tunnel.idle_expired():
                logger.info("closing idle tunnel %s", tunnel.config.profile_id)
                tunnel.close()

    def _reap_loop(self) -> None:
        while not self._stop.wait(self._reap_every_s):
            try:
                self.reap()
            except Exception:
                logger.exception("tunnel reaper")

    def close_all(self) -> None:
        self._stop.set()
        with self._lock:
            tunnels = list(self._tunnels.values())
        for tunnel in tunnels:
            try:
                tunnel.close()
            except Exception:
                pass


TUNNELS = TunnelManager()
atexit.register(TUNNELS.close_all)
