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
    "petclinic.service": {"cpu": {"max_percent": 80}, "memory": {"max_mib": 512}, "kill": {}, "stop": {},
                          "heap": {"min_mib": 32, "max_mib": 512}},
    "nginx.service": {"latency": {"max_ms": 500, "dev": "ens18", "peer": "10.50.1.231", "port": 9966},
                      "loss": {"max_percent": 30, "dev": "ens18", "peer": "10.50.1.231", "port": 9966},
                      "partition": {"max_direction": 2, "dev": "ens18", "peer": "10.50.1.231", "port": 9966}},
    "postgresql@16-plan12.service": {"db_block": {"dev": "lo", "peer": "127.0.0.1", "port": 5432}, "db_pause": {},
                                     "db_stop": {}},
}}


class Host:
    """Answers the few read commands the wrapper asks; records every command in order."""

    def __init__(self):
        self.calls, self.restart, self.root_qdisc, self.timer = [], "on-failure", "fq_codel", "active"
        self.runtime_max, self.fail = "2min", None
        self.pids, self.kill_rc, self.kill_works = ["100"], 0, True
        self.fragment, self.dropins = "", ""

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
        elif "-p FragmentPath --value" in text:
            stdout = self.fragment
        elif "-p DropInPaths --value" in text:
            stdout = self.dropins
        elif "-p Restart --value" in text:
            stdout = self.restart
        elif "RuntimeMaxUSec" in text:
            stdout = self.runtime_max
        elif "is-active" in text and text.endswith(".timer"):
            stdout = self.timer
        elif "qdisc show" in text and text.endswith(" ingress"):
            stdout = ""  # real tc prints nothing when the device has no ingress qdisc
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
    monkeypatch.setattr(module, "RUNTIME_UNITS", tmp_path / "systemd")
    unit = tmp_path / "petclinic.service"
    unit.write_text("[Service]\nType=simple\nExecStart=/usr/bin/java -Xms128m -Xmx768m -jar /opt/petclinic/app.jar\n")
    host.fragment = str(unit)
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



# --- v3: loss, partition and the three database faults ------------------------------------------------------------

DB = "postgresql@16-plan12.service"


def joined(wrapper):
    return [" ".join(c) for c in wrapper.host.calls]


@pytest.mark.parametrize("argv,words", [
    (["arm", "loss", "nginx.service", "31", "60", RUN_ID], "dose must be 1-30"),
    (["arm", "partition", "nginx.service", "3", "60", RUN_ID], "dose must be 1-2"),
    (["arm", "partition", "nginx.service", "0", "60", RUN_ID], "dose must be 1-2"),
    (["arm", "db_pause", DB, "5", "30", RUN_ID], "takes dose 0"),
    (["arm", "db_stop", "petclinic.service", "0", "30", RUN_ID], "not allowed"),      # only the database unit
    (["arm", "kill", DB, "0", "30", RUN_ID], "not allowed"),                          # never kill the retained DB
    (["arm", "stop", DB, "0", "30", RUN_ID], "not allowed"),
])
def test_new_faults_keep_the_grammar_and_the_allow_list(wrapper, capsys, argv, words):
    code, result = call(wrapper, capsys, *argv)
    assert code == 2 and words in result["refused"]
    assert not any(c[0] == wrapper.TC and "add" in c for c in wrapper.host.calls)


def test_loss_drops_only_the_peer_port_after_the_removal_timer(wrapper, capsys):
    code, armed = call(wrapper, capsys, "arm", "loss", "nginx.service", "5", "60", RUN_ID)
    calls = joined(wrapper)
    timer = next(i for i, c in enumerate(calls) if "--on-active=60" in c and "qdisc del dev ens18 root" in c)
    netem = next(i for i, c in enumerate(calls) if "netem loss 5%" in c)
    assert code == 0 and armed["expiry"] == "qdisc removal timer" and timer < netem
    assert any("match ip dst 10.50.1.231/32 match ip dport 9966 0xffff flowid 1:4" in c for c in calls)
    assert not any("ingress" in c for c in calls)
    assert call(wrapper, capsys, "revert", RUN_ID)[1]["reverted"]
    assert [wrapper.TC, "qdisc", "del", "dev", "ens18", "root"] in wrapper.host.calls


def test_one_way_partition_drops_every_request_and_nothing_inbound(wrapper, capsys):
    code, armed = call(wrapper, capsys, "arm", "partition", "nginx.service", "1", "43", RUN_ID)
    calls = joined(wrapper)
    assert code == 0 and armed["both_ways"] is False and any("netem loss 100%" in c for c in calls)
    assert not any("ingress" in c for c in calls)


def test_two_way_partition_adds_an_inbound_drop_with_its_own_timer_and_removes_both(wrapper, capsys):
    code, armed = call(wrapper, capsys, "arm", "partition", "nginx.service", "2", "43", RUN_ID)
    calls = joined(wrapper)
    inbound_timer = next(i for i, c in enumerate(calls) if "--on-active=43" in c and "qdisc del dev ens18 ingress" in c)
    inbound = next(i for i, c in enumerate(calls) if "match ip src 10.50.1.231/32 match ip sport 9966" in c)
    assert code == 0 and armed["both_ways"] and inbound_timer < inbound and "action drop" in calls[inbound]
    assert not any("/bin/sh" in c for c in calls)
    call(wrapper, capsys, "revert", RUN_ID)
    assert [wrapper.TC, "qdisc", "del", "dev", "ens18", "ingress"] in wrapper.host.calls
    assert [wrapper.SYSTEMCTL, "stop", f"aio-fault-{RUN_ID}-restore-in.timer"] in wrapper.host.calls


def test_two_way_partition_never_touches_an_existing_ingress_qdisc(wrapper, capsys, monkeypatch):
    real = wrapper.host

    def host(argv, check=True):
        if argv[-1] == "ingress" and "show" in argv:
            return subprocess.CompletedProcess(argv, 0, "qdisc ingress ffff: parent ffff:fff1", "")
        return real(argv, check)
    monkeypatch.setattr(wrapper, "run", host)
    code, result = call(wrapper, capsys, "arm", "partition", "nginx.service", "2", "43", RUN_ID)
    assert code == 2 and "ingress qdisc" in result["refused"]


def test_db_block_drops_the_app_to_database_port_on_loopback(wrapper, capsys):
    code, armed = call(wrapper, capsys, "arm", "db_block", DB, "0", "30", RUN_ID)
    calls = joined(wrapper)
    assert code == 0 and armed["dev"] == "lo" and any("netem loss 100%" in c for c in calls)
    assert any("match ip dst 127.0.0.1/32 match ip dport 5432 0xffff" in c for c in calls)


def test_db_pause_arms_the_resume_timer_before_it_stops_every_process(wrapper, capsys):
    code, armed = call(wrapper, capsys, "arm", "db_pause", DB, "0", "20", RUN_ID)
    calls = joined(wrapper)
    timer = next(i for i, c in enumerate(calls) if "--on-active=20" in c and "SIGCONT" in c)
    pause = calls.index(f"{wrapper.SYSTEMCTL} kill --kill-whom=all -s SIGSTOP {DB}")
    assert code == 0 and armed["expiry"] == "resume timer" and timer < pause
    assert not any("SIGKILL" in c for c in calls)
    call(wrapper, capsys, "revert", RUN_ID)
    assert [wrapper.SYSTEMCTL, "kill", "--kill-whom=all", "-s", "SIGCONT", DB] in wrapper.host.calls


def test_db_pause_resumes_at_once_when_the_stop_signal_fails(wrapper, capsys):
    wrapper.host.fail = "SIGSTOP"
    code, _ = call(wrapper, capsys, "arm", "db_pause", DB, "0", "20", RUN_ID)
    assert code == 1 and [wrapper.SYSTEMCTL, "kill", "--kill-whom=all", "-s", "SIGCONT", DB] in wrapper.host.calls


def test_db_stop_is_a_clean_stop_after_its_restart_timer(wrapper, capsys):
    code, armed = call(wrapper, capsys, "arm", "db_stop", DB, "0", "30", RUN_ID)
    calls = joined(wrapper)
    timer = next(i for i, c in enumerate(calls) if "--on-active=30" in c and f"start {DB}" in c)
    assert code == 0 and timer < calls.index(f"{wrapper.SYSTEMCTL} stop {DB}") and armed["expiry"] == "restart timer"
    call(wrapper, capsys, "revert", RUN_ID)
    assert [wrapper.SYSTEMCTL, "start", DB] in wrapper.host.calls


def test_a_timed_database_fault_still_blocks_a_second_fault_on_the_host(wrapper, capsys):
    call(wrapper, capsys, "arm", "db_pause", DB, "0", "20", RUN_ID)
    code, result = call(wrapper, capsys, "arm", "cpu", "petclinic.service", "10", "60", OTHER)
    assert code == 2 and "another fault" in result["refused"]


# --- heap: a smaller -Xmx through a runtime drop-in, restore timer first (Track A's misconfiguration as a fault) ---

def _dropin(wrapper):
    return wrapper.RUNTIME_UNITS / "petclinic.service.d" / f"90-aio-fault-{RUN_ID}.conf"


def test_heap_arms_the_restore_timer_then_writes_the_dropin_and_restarts(wrapper, capsys):
    code, armed = call(wrapper, capsys, "arm", "heap", "petclinic.service", "64", "60", RUN_ID)
    assert code == 0 and armed["armed"] and armed["old_xmx_mib"] == 768 and armed["expiry"] == "restore timer"
    order = [" ".join(c) for c in wrapper.host.calls]
    timer = next(i for i, c in enumerate(order) if "--on-active=60" in c and f"{wrapper.SELF} revert {RUN_ID}" in c)
    restart = order.index(f"{wrapper.SYSTEMCTL} restart --no-block petclinic.service")
    assert timer < order.index(f"{wrapper.SYSTEMCTL} daemon-reload") < restart
    assert _dropin(wrapper).read_text() == (
        "[Service]\nExecStart=\nExecStart=/usr/bin/java -Xms64m -Xmx64m -jar /opt/petclinic/app.jar\n")
    status = call(wrapper, capsys, "status", RUN_ID)[1]
    assert status["known"] and status["fault_unit_state"] == "active"


def test_heap_revert_removes_the_dropin_and_restarts_once(wrapper, capsys):
    call(wrapper, capsys, "arm", "heap", "petclinic.service", "256", "60", RUN_ID)
    assert "-Xms128m -Xmx256m" in _dropin(wrapper).read_text()   # -Xms is only lowered when above the new limit
    wrapper.host.calls.clear()
    code, done = call(wrapper, capsys, "revert", RUN_ID)
    assert code == 0 and done["reverted"] and not _dropin(wrapper).exists()
    assert done["service_state"] == "restart_queued"
    assert [" ".join(c) for c in wrapper.host.calls][:3] == [
        f"{wrapper.SYSTEMCTL} stop aio-fault-{RUN_ID}-restore.timer", f"{wrapper.SYSTEMCTL} daemon-reload",
        f"{wrapper.SYSTEMCTL} restart --no-block petclinic.service"]
    assert call(wrapper, capsys, "revert", RUN_ID)[1]["reverted"] is False


@pytest.mark.parametrize("change,dose,words", [
    ({"exec": "ExecStart=/usr/bin/java -Xmx256m -jar a.jar"}, "300", "not below the current -Xmx"),
    ({}, "16", "at least 32 MiB"),
    ({}, "600", "dose must be 1-512"),
    ({"dropins": "/etc/systemd/system/petclinic.service.d/override.conf"}, "64", "already has drop-ins"),
    ({"exec": "ExecStart=/usr/bin/java -Xmx768m -Xmx512m -jar a.jar"}, "64", "exactly once"),
    ({"exec": "ExecStart=/usr/bin/java -jar a.jar\nExecStart=/bin/true"}, "64", "exactly one ExecStart"),
])
def test_heap_refuses_what_it_cannot_change_exactly(wrapper, capsys, change, dose, words):
    if "dropins" in change:
        wrapper.host.dropins = change["dropins"]
    if "exec" in change:
        Path(wrapper.host.fragment).write_text("[Service]\n" + change["exec"] + "\n")
    code, result = call(wrapper, capsys, "arm", "heap", "petclinic.service", dose, "60", RUN_ID)
    assert code == 2 and words in result["refused"]
    assert not (wrapper.RUNTIME_UNITS / "petclinic.service.d").exists() and not list(wrapper.STATE_DIR.glob("*.json"))
    assert not any(c[0] == wrapper.SYSTEMD_RUN or "restart" in c for c in wrapper.host.calls)


def test_heap_is_never_changed_when_the_timer_did_not_arm(wrapper, capsys):
    wrapper.host.timer = "inactive"
    code, result = call(wrapper, capsys, "arm", "heap", "petclinic.service", "64", "60", RUN_ID)
    assert code == 1 and "did not arm" in result["error"]
    assert not _dropin(wrapper).exists() and not list(wrapper.STATE_DIR.glob("*.json"))
    assert not any("restart" in c for c in wrapper.host.calls)


def test_heap_is_undone_when_the_restart_fails(wrapper, capsys):
    wrapper.host.fail = "restart --no-block"
    code, result = call(wrapper, capsys, "arm", "heap", "petclinic.service", "64", "60", RUN_ID)
    assert code == 1 and "CalledProcessError" in result["error"]
    assert not _dropin(wrapper).exists()
    # the undo's own restart failed as well: state and restore timer stay, so the timer's revert finishes it
    assert list(wrapper.STATE_DIR.glob("*.json"))
    assert [wrapper.SYSTEMCTL, "stop", f"aio-fault-{RUN_ID}-restore.timer"] not in wrapper.host.calls
