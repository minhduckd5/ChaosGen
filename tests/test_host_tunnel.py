"""Bare Metal profile tunnel: config, OpenSSH command, failure messages and routes. No network or ssh is used."""
import socket
import sys
from threading import Lock
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from chaosgen.api.routes import telemetry
from chaosgen.modules import profile_tunnel as pt
from tests.test_host_evidence import PROFILE, plan12_host
from tests.test_profile_tunnel import HEADERS, FakeParts, manager  # noqa: F401  (fixture)


def host(tunnel=None, **fields):
    return {**plan12_host(), "hostname": "192.0.2.32", "user": "lab", "port": 22, "key_path": "",
            "tunnel": {"enabled": True, **(tunnel or {})}, **fields}


def test_config_forwards_the_prometheus_url_port_to_the_host():
    config = pt.host_config_from_profile(host())
    assert config.forwards() == [("prometheus", 9090, 19090)]
    assert (config.host, config.user, config.port, config.idle_minutes) == ("192.0.2.32", "lab", 22, 5)
    assert pt.host_config_from_profile(host({"enabled": False})) is None
    with_loki = pt.host_config_from_profile(host({"loki_port": 3101}, loki_url="http://127.0.0.1:19390"))
    assert with_loki.forwards() == [("prometheus", 9090, 19090), ("loki", 3101, 19390)]


@pytest.mark.parametrize("change, words", [
    ({"prometheus_url": "http://192.0.2.32:9090"}, "127.0.0.1"),
    ({"hostname": " "}, "hostname"),
    ({"loki_url": "http://127.0.0.1:19090"}, "different local ports"),
    ({"loki_url": "http://192.0.2.32:3100"}, "Loki URL"),
])
def test_half_set_up_host_tunnels_are_refused(change, words):
    with pytest.raises(pt.TunnelConfigError, match=words):
        pt.host_config_from_profile(host(**change))


class FakeSsh:
    """Popen stand-in: records the command, then exits at once with the given stderr."""

    def __init__(self, stderr_text):
        self.stderr_text = stderr_text
        self.cmd = None

    def __call__(self, cmd, stderr=None, **kwargs):
        self.cmd = cmd
        stderr.write(self.stderr_text.encode())
        return SimpleNamespace(poll=lambda: 255, terminate=lambda: None, wait=lambda timeout=None: 255, kill=lambda: None)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.parametrize("stderr, words", [
    ("Host key verification failed.\r\n", "No trusted host key"),
    ("@ WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED! @\nHost key verification failed.\n", "host key changed"),
    ("lab@192.0.2.32: Permission denied (publickey).\n", "refused the login"),
    ("ssh: connect to host 192.0.2.32 port 22: Connection timed out\n", "unreachable"),
])
def test_ssh_is_strict_about_host_keys_and_failures_read_plainly(monkeypatch, tmp_path, stderr, words):
    key = tmp_path / "id_lab"
    key.write_text("synthetic")
    port = free_port()
    fake = FakeSsh(stderr)
    monkeypatch.setattr(pt.subprocess, "Popen", fake)
    config = pt.host_config_from_profile(host(prometheus_url=f"http://127.0.0.1:{port}", key_path=str(key),
                                              jump_hosts=["gw@198.51.100.7"]))
    with pytest.raises(pt.TunnelError, match=words):
        pt._HostSshParts(config)
    cmd = " ".join(fake.cmd)
    assert "StrictHostKeyChecking=yes" in cmd and "accept-new" not in cmd and "BatchMode=yes" in cmd
    assert f"-L 127.0.0.1:{port}:127.0.0.1:9090" in cmd and "-J gw@198.51.100.7" in cmd
    assert fake.cmd[-1] == "lab@192.0.2.32" and "synthetic" not in cmd


def test_a_local_port_already_served_is_named(monkeypatch):
    monkeypatch.setattr(pt.subprocess, "Popen", lambda *a, **k: pytest.fail("ssh must not start"))
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        port = busy.getsockname()[1]
        config = pt.host_config_from_profile(host(prometheus_url=f"http://127.0.0.1:{port}"))
        with pytest.raises(pt.TunnelError, match=f"Local port {port} is already in use"):
            pt._HostSshParts(config)


def test_missing_key_file_is_a_config_error(tmp_path):
    with pytest.raises(pt.TunnelConfigError, match="key file not found"):
        pt._HostSshParts(pt.host_config_from_profile(host(key_path=str(tmp_path / "none"))))


def test_the_default_opener_picks_ssh_for_host_profiles(monkeypatch):
    monkeypatch.setattr(pt, "_HostSshParts", lambda config: ("host", config))
    monkeypatch.setattr(pt, "_SshParts", lambda config: ("k8s", config))
    assert pt._open_parts(pt.host_config_from_profile(host()))[0] == "host"


@pytest.fixture
def client(monkeypatch, manager):  # noqa: F811
    from chaosgen.config import secrets
    from chaosgen.config import settings as config

    monkeypatch.delenv("CHAOSGEN_GATEWAY_SECRET", raising=False)
    document = config.ChaosGenSettings.model_validate({"connect": {"host_profiles": [host()]}})
    monkeypatch.setattr(config, "load_settings", lambda: document)
    monkeypatch.setattr(secrets, "read_secrets_file", lambda: {})
    monkeypatch.setattr(pt, "TUNNELS", manager)
    app = FastAPI()
    app.include_router(telemetry.router)
    app.state.orchestrator = SimpleNamespace(pending_experiments=[], set_audit_context=lambda **k: None)
    app.state.mutating_lock = Lock()
    with TestClient(app) as c:
        yield c


def test_host_profile_tunnel_is_listed_opened_and_held_by_test(client, monkeypatch, manager):  # noqa: F811
    from chaosgen.ingestion import live_evidence

    rows = client.get("/v1/telemetry/tunnels", headers=HEADERS).json()["tunnels"]
    assert [(r["profile_id"], r["state"], r["name"]) for r in rows] == [(PROFILE, "idle", "plan12")]
    opened = client.post(f"/v1/telemetry/systems/{PROFILE}/tunnel/open", headers=HEADERS).json()
    assert opened["state"] == "up" and opened["ports"] == [19090]
    assert client.post(f"/v1/telemetry/systems/{PROFILE}/tunnel/close", headers=HEADERS).json()["state"] == "idle"
    seen = []
    def vector(self, expression, at=None):
        seen.append(manager.status(PROFILE)["in_use"])
        return [{"metric": {}, "value": [0, "1"]}]
    monkeypatch.setattr(live_evidence.Prometheus, "vector", vector)
    body = client.post(f"/v1/telemetry/systems/{PROFILE}/test", headers=HEADERS).json()
    assert body["ok"] is True and seen and all(n == 1 for n in seen)


PARENT = """
import subprocess, sys, tempfile, time
from chaosgen.modules import profile_tunnel as pt
child = pt._spawn([sys.executable, "-c", "import time; time.sleep(120)"], tempfile.TemporaryFile())
print(child.pid, flush=True)
time.sleep(120)
"""


def _alive(pid: int) -> bool:
    import os
    if os.name == "nt":
        import ctypes
        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.OpenProcess.restype = ctypes.c_void_p
        handle = kernel32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if not handle:
            return False
        try:
            return kernel32.WaitForSingleObject(ctypes.c_void_p(handle), 0) == 0x102  # WAIT_TIMEOUT: still running
        finally:
            kernel32.CloseHandle(ctypes.c_void_p(handle))
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    # A killed child of a dead parent may linger as a zombie until init reaps it.
    try:
        with open(f"/proc/{pid}/stat") as stat:
            return stat.read().split(")")[-1].split()[0] != "Z"
    except FileNotFoundError:
        return False


@pytest.mark.skipif(sys.platform == "darwin", reason="no parent-death binding on macOS")
def test_a_force_killed_aio_takes_its_tunnel_helper_with_it():
    """2026-11-30: Stop-Process -Force on the API skipped atexit and left ssh.exe holding the tunnel port."""
    import subprocess
    import time
    from pathlib import Path

    parent = subprocess.Popen([sys.executable, "-c", PARENT], stdout=subprocess.PIPE, text=True,
                              cwd=Path(__file__).resolve().parents[1])
    try:
        child = int(parent.stdout.readline())
        assert _alive(child)
        parent.kill()  # TerminateProcess / SIGKILL: no atexit, no cleanup in the parent
        parent.wait(timeout=10)
        deadline = time.monotonic() + 10
        while _alive(child) and time.monotonic() < deadline:
            time.sleep(0.2)
        assert not _alive(child)
    finally:
        if parent.poll() is None:
            parent.kill()
