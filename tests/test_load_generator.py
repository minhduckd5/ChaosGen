"""Load faults (B4): planned like any host fault, run by AIO itself. Nothing connects to a host or a network."""
import threading
import time

import pytest

from chaosgen.config.settings import HostConnectProfile
from chaosgen.evaluation.host_fault_plan import plan_host_fault
from chaosgen.evaluation.host_scenario import check_scenario
from chaosgen.lab import load_generator as lg
from chaosgen.lab.host_fault_executor import SshTransport, TransportError


def plan12(max_rps=10, **load):
    return HostConnectProfile.model_validate({
        "profile_id": "0a3597336475", "name": "plan12", "hostname": "10.50.1.230", "user": "aio-chaos", "port": 22,
        "telemetry": {"max_fault_seconds": 300, "load": {"max_rps": max_rps, "paths": ["/a", "/b"], **load}, "units": [
            {"name": "frontend-host", "resources": "node_exporter", "job": "nodes", "instance": "10.50.1.230:9100",
             "ssh_host": "10.50.1.230", "service": "nginx.service", "role": "target",
             "allowed_faults": ["latency", "load", "load_ramp"]},
            {"name": "backend-jvm", "resources": "jvm_actuator", "job": "app", "instance": "10.50.1.231:9966",
             "ssh_host": "10.50.1.231", "service": "petclinic.service", "role": "target", "allowed_faults": ["cpu"]},
        ]}})


def failed(result):
    return {c["check"] for c in result["checks"] if c["status"] == "fail"}


def test_load_plans_a_local_run_capped_by_the_profiles_rate_limit():
    result = plan_host_fault(plan12(), "frontend-host", "load_ramp", 10, 300)
    assert result["valid"], result["checks"]
    plan = result["plan"]
    assert plan["executor"] == "local"
    assert plan["wrapper_argv"][:4] == ["chaosgen", "local", "load", "arm"]
    assert plan["wrapper_argv"][5] == "nginx.service"
    assert plan["load"] == {"remote_port": 8080, "paths": ["/a", "/b"], "timeout_seconds": 5.0,
                            "clients": 1, "client_header": ""}
    over = plan_host_fault(plan12(), "frontend-host", "load", 11, 60)
    assert failed(over) == {"dose"} and "load limit" in next(c["detail"] for c in over["checks"] if c["check"] == "dose")


def test_host_wrapper_faults_keep_their_plan_shape():
    plan = plan_host_fault(plan12(), "frontend-host", "latency", 200, 60)["plan"]
    assert "executor" not in plan and plan["wrapper_argv"][:3] == ["sudo", "-n", "/usr/local/sbin/aio-fault"]


def test_load_path_must_be_a_url_path():
    with pytest.raises(ValueError):
        plan12(paths=["http://elsewhere/"])


def test_load_may_share_a_stage_with_a_fault_on_the_host_it_loads_but_only_once():
    step = lambda fault, dose: {"unit": "frontend-host", "fault": fault, "dose": dose, "seconds": 120}  # noqa: E731
    ok = check_scenario(plan12(), {"name": "S3", "gap_seconds": 30, "stages": [{"steps": [step("load", 5), step("latency", 300)]}]})
    assert ok["valid"], [c for c in ok["checks"] if c["status"] == "fail"]
    two = check_scenario(plan12(), {"name": "x", "gap_seconds": 30, "stages": [{"steps": [step("load", 5), step("load_ramp", 5)]}]})
    assert {c["check"] for c in two["checks"] if c["status"] == "fail"} == {"one load per stage"}
    hosts = check_scenario(plan12(), {"name": "x", "gap_seconds": 30, "stages": [{"steps": [step("latency", 5), step("latency", 9)]}]})
    assert "one fault per host" in {c["check"] for c in hosts["checks"] if c["status"] == "fail"}


@pytest.mark.parametrize("fault,elapsed,due", [
    ("load", 0, 0), ("load", 10, 50), ("load", 999, 300),
    ("load_ramp", 15, 18), ("load_ramp", 30, 75), ("load_ramp", 45, 150), ("load_ramp", 60, 225)])
def test_requests_due_follows_the_flat_or_ramped_rate(fault, elapsed, due):
    assert lg.requests_due(fault, 5, 60, elapsed) == due


class Clock:
    def __init__(self):
        self.now, self.lock = 0.0, threading.Lock()

    def __call__(self):
        with self.lock:
            return self.now

    def sleep(self, seconds):
        time.sleep(0.01)  # real time for the worker pool to drain its queue; the run's own clock jumps 0.5 s
        with self.lock:
            self.now += 0.5


def transport(fetch, clock, closed):
    return lg.LocalLoadTransport(lambda: ("http://127.0.0.1:1", lambda: closed.append(True)), ["/a", "/b"], 2.0,
                                 fetch=fetch, clock=clock, sleep=clock.sleep)


def test_arm_runs_to_the_planned_end_by_itself_and_revert_reports_the_counts():
    clock, closed, urls = Clock(), [], []
    lock = threading.Lock()

    def fetch(url, timeout):
        with lock:
            urls.append(url)
        if url.endswith("/b"):
            return 503
        return 200

    t = transport(fetch, clock, closed)
    wrapper = ["chaosgen", "local", "load"]
    assert t.call([*wrapper, "identity", "nginx.service"])["local"] is True
    armed = t.call([*wrapper, "arm", "load", "nginx.service", "4", "10", "r1"])
    assert armed["armed"] is True and armed["expiry"]
    t.runs["r1"].thread.join(timeout=10)
    assert not t.runs["r1"].thread.is_alive() and closed == [True]  # self-expiry closed the forward
    answer = t.call([*wrapper, "revert", "r1"])
    stats = answer["load"]
    # the clock ticks 0.5 s, so the run stops at its planned end a tick or so short of the ideal 40; never over it
    assert "reverted" in answer and stats["planned"] - 2 <= stats["sent"] <= 40 and 36 <= stats["planned"] <= 40 and stats["skipped"] == 0 and stats["errors"] == 0
    assert sum(stats["by_class"].values()) == stats["sent"] and set(stats["by_class"]) == {"2xx", "5xx"}
    assert {u.rsplit("/", 1)[1] for u in urls} == {"a", "b"}


def test_revert_stops_early_and_a_failing_request_counts_as_an_error():
    clock, closed = Clock(), []

    def fetch(url, timeout):
        raise OSError("refused")

    t = transport(fetch, clock, closed)
    t.call(["chaosgen", "local", "load", "arm", "load", "nginx.service", "2", "300", "r2"])
    answer = t.call(["chaosgen", "local", "load", "revert", "r2"])
    assert answer["reverted"] is True and closed == [True]
    assert answer["load"]["sent"] < 600 and answer["load"]["errors"] == answer["load"]["sent"]
    n = answer["load"]["errors"]
    assert answer["load"]["error_kinds"] == ({"OSError": n} if n else {})
    assert t.call(["chaosgen", "local", "load", "revert", "unknown"])["reverted"] is True


def test_a_forward_that_does_not_open_means_not_armed():
    def no_forward():
        raise TransportError("load forward closed")

    t = lg.LocalLoadTransport(no_forward, ["/"], 2.0)
    assert "error" in t.call(["chaosgen", "local", "load", "arm", "load", "nginx.service", "2", "60", "r3"])


class Proc:
    def __init__(self, exits=None):
        self.exits, self.returncode, self.terminated = exits, None, False

    def poll(self):
        if self.exits is not None:
            self.returncode = self.exits
        return self.returncode

    def terminate(self):
        self.terminated = True

    def wait(self, timeout):
        self.returncode = 0


def test_ssh_forward_uses_the_fault_transport_options_and_reports_a_refused_forward():
    seen = []
    ssh = SshTransport("10.50.1.230", "aio-chaos", identity_file="k")
    proc = Proc()
    forward = lg.SshForward(ssh, 8080, popen=lambda argv, **kw: seen.append(argv) or proc, connect=lambda port: True)
    base, close = forward.open()
    argv = seen[0]
    assert argv[:2] == ["ssh", "-p"] and "StrictHostKeyChecking=yes" in argv and "ExitOnForwardFailure=yes" in argv
    assert argv[argv.index("-L") + 1].endswith(":127.0.0.1:8080") and argv[-1] == "aio-chaos@10.50.1.230"
    assert base.startswith("http://127.0.0.1:")
    close()
    assert proc.terminated
    refused = lg.SshForward(ssh, 8080, popen=lambda argv, **kw: Proc(exits=255), connect=lambda port: False)
    with pytest.raises(TransportError, match="refuse port forwarding"):
        refused.open()


def test_live_error_share_counts_unanswered_and_5xx_since_the_last_read_not_429():
    t = lg.LocalLoadTransport(lambda: ("http://x", lambda: None), ["/"], 2.0)
    run = t.runs["r"] = lg._Run("r", "load", 5, 60)
    assert t.live_error_share("r") is None and t.live_error_share("missing") is None
    run.by_class, run.errors = {"2xx": 6, "4xx": 2, "5xx": 1}, 1  # 10 finished: 1 unanswered + 1 server error
    assert t.live_error_share("r") == 0.2
    assert t.live_error_share("r") is None  # nothing new finished
    run.by_class["4xx"] += 10  # only 429s since: answers, not failures
    assert t.live_error_share("r") == 0.0


def test_many_clients_need_a_header_and_rotate_ids_so_each_client_sends_its_share():
    no_header = plan_host_fault(plan12(clients=50), "frontend-host", "load", 10, 60)["plan"]["load"]
    assert no_header["clients"] == 1  # without a header the entry point cannot tell clients apart
    load = plan_host_fault(plan12(clients=3, client_header="X-AIO-Client", remote_port=8081),
                           "frontend-host", "load", 10, 60)["plan"]["load"]
    assert (load["clients"], load["client_header"], load["remote_port"]) == (3, "X-AIO-Client", 8081)
    with pytest.raises(ValueError):
        plan12(client_header="Host")  # only an X- header, so a surge cannot rewrite routing headers

    clock, closed, seen = Clock(), [], []
    lock = threading.Lock()

    def fetch(url, timeout, headers=None):
        with lock:
            seen.append((headers or {}).get("X-AIO-Client"))
        return 200

    t = lg.LocalLoadTransport(lambda: ("http://127.0.0.1:1", lambda: closed.append(True)), ["/a"], 2.0, fetch=fetch,
                              clients=3, client_header="X-AIO-Client", clock=clock, sleep=clock.sleep)
    t.call(["chaosgen", "local", "load", "arm", "load", "nginx.service", "6", "10", "r4abcdefgh"])
    t.runs["r4abcdefgh"].thread.join(timeout=10)
    stats = t.call(["chaosgen", "local", "load", "revert", "r4abcdefgh"])["load"]
    assert stats["clients"] == 3 and set(seen) == {"aio-r4abcdef-0", "aio-r4abcdef-1", "aio-r4abcdef-2"}
    counts = [seen.count(c) for c in set(seen)]
    assert max(counts) - min(counts) <= 1  # round robin: every client gets an equal share of the dose
