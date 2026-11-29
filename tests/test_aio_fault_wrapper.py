"""deploy/host/aio-fault: grammar, allow list, expiry-first arming and revert, with a fake command runner.

Nothing runs systemd, tc or stress-ng. ADR hypotheses H2 (no exceed) and H3 (protected) are checked here at
the wrapper; H1 (partition) and H4 (abort) need a disposable host.
"""
import importlib.machinery
import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

SOURCE = Path(__file__).resolve().parents[1] / "deploy/host/aio-fault"
RUN_ID, OTHER = "0123456789abcdef", "fedcba9876543210"
ALLOW = {"max_seconds": 120, "services": {
    "petclinic.service": {"cpu": {"max_percent": 80}, "memory": {"max_mib": 512}, "kill": {}, "stop": {}},
    "nginx.service": {"latency": {"max_ms": 500, "dev": "ens18", "peer": "10.50.1.231", "port": 9966}},
}}


class Host:
    """Answers the few read commands the wrapper asks; records every command in order."""

    def __init__(self):
        self.calls, self.restart, self.root_qdisc, self.timer = [], "on-failure", "fq_codel", "active"
        self.runtime_max, self.fail = "2min", None
        self.pids, self.kill_rc, self.kill_works = ["100"], 0, True

    def __call__(self, argv, check=True):
        self.calls.append(argv)
        text = " ".join(argv)
        if self.fail and self.fail in text:
            raise subprocess.CalledProcessError(1, argv)
        stdout = ""
        if " kill " in f" {text} ":
            if self.kill_works:
                self.pids.append("0")
            if check and self.kill_rc:
                raise subprocess.CalledProcessError(self.kill_rc, argv)
            return subprocess.CompletedProcess(argv, self.kill_rc, "", "")
        if "-p MainPID --value" in text:
            stdout = self.pids[-1]
        elif "-p Restart --value" in text:
            stdout = self.restart
        elif "RuntimeMaxUSec" in text:
            stdout = self.runtime_max
        elif "is-active" in text and text.endswith(".timer"):
            stdout = self.timer
        elif "qdisc show" in text:
            stdout = f"qdisc {self.root_qdisc} 0: root refcnt 2"
        elif "is-active" in text:
            stdout = "active"
        return subprocess.CompletedProcess(argv, 0, stdout, "")


@pytest.fixture
def wrapper(tmp_path, monkeypatch):
    loader = importlib.machinery.SourceFileLoader("aio_fault", str(SOURCE))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("aio_fault", loader))
    loader.exec_module(module)
    (tmp_path / "allow.json").write_text(json.dumps(ALLOW))
    (tmp_path / "stress-ng").write_text("")
    host = Host()
    monkeypatch.setattr(module, "CONFIG", tmp_path / "allow.json")
    monkeypatch.setattr(module, "STATE_DIR", tmp_path / "run")
    monkeypatch.setattr(module, "STRESS", str(tmp_path / "stress-ng"))
    monkeypatch.setattr(module, "POSIX", False)
    monkeypatch.setattr(module, "run", host)
    module.host = host
    return module


def call(wrapper, capsys, *argv):
    code = wrapper.main(list(argv))
    return code, json.loads(capsys.readouterr().out)


@pytest.mark.parametrize("argv,words", [
    (["arm", "cpu", "petclinic.service", "81", "60", RUN_ID], "dose must be 1-80"),           # H2: over the host's cap
    (["arm", "cpu", "petclinic.service", "20", "121", RUN_ID], "seconds must be 10-120"),
    (["arm", "latency", "petclinic.service", "100", "60", RUN_ID], "not allowed"),             # H3: not listed
    (["arm", "kill", "postgresql.service", "0", "60", RUN_ID], "not allowed"),
    (["arm", "kill", "petclinic.service;id", "0", "60", RUN_ID], "systemd .service"),
    (["arm", "kill", "petclinic.service", "5", "60", RUN_ID], "takes dose 0"),
    (["arm", "cpu", "petclinic.service", "20", "60", "../../etc"], "run id"),
    (["arm", "cpu", "petclinic.service", "-1", "60", RUN_ID], "whole number"),
    (["rm", "-rf", "/"], "usage"),
])
def test_requests_outside_grammar_or_allow_list_change_nothing(wrapper, capsys, argv, words):
    code, result = call(wrapper, capsys, *argv)
    assert code == 2 and words in result["refused"]
    assert not any(c[0] in (wrapper.SYSTEMD_RUN, wrapper.TC) or "kill" in c or "stop" in c for c in wrapper.host.calls)


def test_cpu_runs_as_a_self_expiring_unit_and_reverts(wrapper, capsys):
    code, armed = call(wrapper, capsys, "arm", "cpu", "petclinic.service", "20", "60", RUN_ID)
    assert code == 0 and armed["armed"] and armed["expiry"] == "RuntimeMaxSec"
    start = wrapper.host.calls[0]
    assert start[0] == wrapper.SYSTEMD_RUN and "RuntimeMaxSec=60" in start and "CPUQuota=20%" in start
    code, done = call(wrapper, capsys, "revert", RUN_ID)
    assert code == 0 and done["reverted"] and [wrapper.SYSTEMCTL, "stop", f"aio-fault-{RUN_ID}"] in wrapper.host.calls
    assert call(wrapper, capsys, "revert", RUN_ID)[1]["reverted"] is False  # idempotent


def test_a_stress_unit_without_its_expiry_is_stopped_at_once(wrapper, capsys):
    wrapper.host.runtime_max = "infinity"
    code, result = call(wrapper, capsys, "arm", "memory", "petclinic.service", "256", "60", RUN_ID)
    assert code == 1 and "RuntimeMaxSec" in result["error"]
    assert wrapper.host.calls[-1] == [wrapper.SYSTEMCTL, "stop", f"aio-fault-{RUN_ID}"]


def test_stop_arms_the_restart_timer_before_stopping(wrapper, capsys):
    code, _ = call(wrapper, capsys, "arm", "stop", "petclinic.service", "0", "60", RUN_ID)
    order = [" ".join(c) for c in wrapper.host.calls]
    timer = next(i for i, c in enumerate(order) if "--on-active=60" in c and "start petclinic.service" in c)
    stop = order.index(f"{wrapper.SYSTEMCTL} stop petclinic.service")
    assert code == 0 and timer < stop


def test_stop_is_never_sent_when_the_timer_did_not_arm(wrapper, capsys):
    wrapper.host.timer = "inactive"
    code, result = call(wrapper, capsys, "arm", "stop", "petclinic.service", "0", "60", RUN_ID)
    assert code == 1 and "did not arm" in result["error"]
    assert [wrapper.SYSTEMCTL, "stop", "petclinic.service"] not in wrapper.host.calls


def test_kill_needs_a_restart_policy(wrapper, capsys):
    wrapper.host.restart = "no"
    code, result = call(wrapper, capsys, "arm", "kill", "petclinic.service", "0", "60", RUN_ID)
    assert code == 2 and "leave it down" in result["refused"]
    wrapper.host.restart = "always"
    assert call(wrapper, capsys, "arm", "kill", "petclinic.service", "0", "60", RUN_ID)[0] == 0


def test_kill_targets_only_the_main_process_and_trusts_mainpid_over_exit_code(wrapper, capsys):
    wrapper.host.kill_rc = 1  # Plan12 VM231: the JVM died but systemctl kill still exited 1
    code, armed = call(wrapper, capsys, "arm", "kill", "petclinic.service", "0", "60", RUN_ID)
    assert code == 0 and armed["killed_pid"] == "100"
    assert [wrapper.SYSTEMCTL, "kill", "--kill-whom=main", "-s", "SIGKILL", "petclinic.service"] in wrapper.host.calls


def test_kill_fails_when_the_main_process_survives(wrapper, capsys, monkeypatch):
    monkeypatch.setattr(wrapper, "KILL_WAIT_SECONDS", 0)
    wrapper.host.kill_works, wrapper.host.kill_rc = False, 1
    code, result = call(wrapper, capsys, "arm", "kill", "petclinic.service", "0", "60", RUN_ID)
    assert code == 1 and "still running" in result["error"]


def test_kill_is_refused_without_a_main_process(wrapper, capsys):
    wrapper.host.pids = ["0"]
    code, result = call(wrapper, capsys, "arm", "kill", "petclinic.service", "0", "60", RUN_ID)
    assert code == 2 and "no main process" in result["refused"]
    assert not any("kill" in c for c in wrapper.host.calls)


def test_latency_filters_one_peer_behind_a_timer_and_rolls_back_on_failure(wrapper, capsys):
    code, _ = call(wrapper, capsys, "arm", "latency", "nginx.service", "100", "60", RUN_ID)
    text = [" ".join(c) for c in wrapper.host.calls]
    timer = next(i for i, c in enumerate(text) if "--on-active=60" in c and "qdisc del dev ens18 root" in c)
    change = next(i for i, c in enumerate(text) if "netem delay 100ms" in c)
    assert code == 0 and timer < change
    assert any("match ip dst 10.50.1.231/32 match ip dport 9966" in c for c in text)
    call(wrapper, capsys, "revert", RUN_ID)

    wrapper.host.fail = "netem"
    code, _ = call(wrapper, capsys, "arm", "latency", "nginx.service", "100", "60", OTHER)
    assert code == 1 and wrapper.host.calls[-2][1:] == ["qdisc", "del", "dev", "ens18", "root"]


def test_custom_root_qdisc_and_ssh_port_are_refused(wrapper, capsys, tmp_path):
    wrapper.host.root_qdisc = "htb"
    assert call(wrapper, capsys, "arm", "latency", "nginx.service", "100", "60", RUN_ID)[0] == 2
    allow = json.loads(json.dumps(ALLOW))
    allow["services"]["nginx.service"]["latency"]["port"] = 22
    (tmp_path / "allow.json").write_text(json.dumps(allow))
    wrapper.host.root_qdisc = "fq_codel"
    assert "other than 22" in call(wrapper, capsys, "arm", "latency", "nginx.service", "100", "60", RUN_ID)[1]["refused"]


def test_one_fault_per_host(wrapper, capsys):
    assert call(wrapper, capsys, "arm", "cpu", "petclinic.service", "20", "60", RUN_ID)[0] == 0
    code, result = call(wrapper, capsys, "arm", "kill", "petclinic.service", "0", "60", OTHER)
    assert code == 2 and "still active" in result["refused"]


def test_identity_is_read_only_and_allow_listed(wrapper, capsys):
    code, result = call(wrapper, capsys, "identity", "petclinic.service")
    assert code == 0 and result["service"] == "petclinic.service"
    assert all(c[:2] == [wrapper.SYSTEMCTL, "show"] for c in wrapper.host.calls)
    assert call(wrapper, capsys, "identity", "postgresql.service")[0] == 2
