"""Bare Metal executor flow with a fake SSH transport, fake Prometheus and a fake clock. No host is contacted."""
import json
import subprocess

import pytest

from chaosgen.lab import host_fault_executor as hx
from chaosgen.storage.audit import AuditStore, experiment_windows

RUN = "0123456789abcdef"
PLAN = {"run_id": RUN, "unit": "backend-jvm", "fault": "cpu", "dose": 20, "seconds": 60,
        "ssh": {"host": "10.50.1.231", "user": "aio-chaos", "port": 22, "jump_hosts": []},
        "wrapper_argv": ["sudo", "-n", "/usr/local/sbin/aio-fault", "arm", "cpu", "petclinic.service", "20", "60", RUN]}
HEALTHY = {"error_share": {"web": 0.0}, "down_units": []}


class Clock:
    def __init__(self):
        self.now = 1_800_000_000.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class FakeHost:
    def __init__(self, arm=None, revert_failures=0, lost=()):
        self.calls, self.arm, self.revert_failures = [], arm, revert_failures
        self.lost = set(lost)  # 1-based indexes of the calls that fail as if the host were unreachable

    def call(self, remote):
        self.calls.append(remote)
        verb = remote[3]
        if len(self.calls) in self.lost:
            raise hx.TransportError("ssh did not finish: TimeoutExpired")
        if verb == "identity":
            return {"service": remote[4], "main_pid": "4242", "invocation_id": "abc", "state": "active"}
        if verb == "arm":
            return self.arm if self.arm is not None else {"armed": True, "expiry": "RuntimeMaxSec", "run_id": RUN}
        if verb == "revert":
            if self.revert_failures:
                self.revert_failures -= 1
                raise hx.TransportError("ssh exit 255 with no wrapper answer")
            return {"reverted": True, "run_id": RUN}
        raise AssertionError(remote)

    def verbs(self):
        return [c[3] for c in self.calls]


class Samples:
    def __init__(self, *rows, then=HEALTHY):
        self.rows, self.then = list(rows), then

    def sample(self):
        return self.rows.pop(0) if self.rows else self.then


@pytest.fixture
def audit(tmp_path):
    return AuditStore(tmp_path / "audit.jsonl")


def run(audit, host, probe, **kw):
    clock = Clock()
    receipt = hx.execute(PLAN, transport=host, probe=probe, audit=audit, actor="synthetic", profile_id="0a3597336475",
                         approved_by="synthetic-owner", abort_error_percent=5, clock=clock, sleep=clock.sleep, **kw)
    return receipt, clock


def test_clean_run_arms_watches_reverts_and_leaves_an_audited_window(audit):
    host = FakeHost()
    receipt, _ = run(audit, host, Samples())
    assert receipt["outcome"] == "success" and receipt["revert"]["ok"] and receipt["recovery"]["recovered"]
    # One reachability check per 15 s poll of the 60 s fault.
    assert host.verbs() == ["identity", "arm", "identity", "identity", "identity", "identity", "revert", "identity"]
    assert receipt["fault_window"]["end"] - receipt["fault_window"]["start"] == 60
    # Audit timestamps are wall-clock; only the run identity and closure are compared here.
    [window] = experiment_windows(audit.iter_events())
    assert (window["run_id"], window["closed"], window["infra_id"]) == (RUN, True, "connect-host:0a3597336475")


@pytest.mark.parametrize("first,words", [
    ({"error_share": {"web": 0.2}, "down_units": []}, "web errors"),
    ({"error_share": {"web": 0.0}, "down_units": ["observer"]}, "observer down"),
    ({"error_share": {"web": None}, "down_units": []}, "no traffic"),
])
def test_preflight_blocks_without_arming(audit, first, words):
    host = FakeHost()
    receipt, _ = run(audit, host, Samples(first, then=first))
    assert receipt["outcome"] == "blocked" and words in " ".join(receipt["preflight"]["problems"])
    assert "arm" not in host.verbs() and list(audit.iter_events()) == []


def test_preflight_waits_a_few_polls_for_a_request_but_never_for_errors(audit):
    quiet = {"error_share": {"web": None}, "down_units": []}
    receipt, clock = run(audit, FakeHost(), Samples(quiet, quiet))
    assert receipt["outcome"] == "success" and receipt["preflight"]["samples"] == 3
    blocked, _ = run(audit, FakeHost(), Samples(then=quiet))
    assert blocked["outcome"] == "blocked" and blocked["preflight"]["samples"] == hx.PREFLIGHT_TRAFFIC_POLLS
    erroring, _ = run(audit, FakeHost(), Samples({"error_share": {"web": 0.5}, "down_units": []}))
    assert erroring["outcome"] == "blocked" and erroring["preflight"]["samples"] == 1


def test_wrapper_refusal_reverts_at_once_and_records_failure(audit):
    host = FakeHost(arm={"refused": "dose must be 1-80 for cpu on petclinic.service"})
    receipt, _ = run(audit, host, Samples())
    assert receipt["outcome"] == "failure" and host.verbs() == ["identity", "arm", "revert"]
    assert [e.outcome for e in audit.iter_events() if e.event_type == "inject_finished"] == ["failure"]


def test_sustained_errors_abort_early(audit):
    bad = {"error_share": {"web": 0.3}, "down_units": []}
    receipt, _ = run(audit, FakeHost(), Samples(HEALTHY, bad, bad, bad, bad, bad, bad, bad, bad, bad, bad, then=HEALTHY))
    assert receipt["outcome"] == "aborted" and receipt["abort_after_seconds"] == 30
    assert "for 30s" in receipt["abort_reason"]
    assert receipt["fault_window"]["end"] - receipt["fault_window"]["start"] < 60
    assert {e.event_type for e in audit.iter_events()} >= {"rollback", "inject_finished"}


def test_a_short_error_blip_does_not_abort(audit):
    blip = {"error_share": {"web": 0.3}, "down_units": []}
    receipt, _ = run(audit, FakeHost(), Samples(HEALTHY, blip, HEALTHY))
    assert receipt["outcome"] == "success" and receipt["abort_reason"] is None


def test_non_target_unit_down_twice_aborts(audit):
    down = {"error_share": {"web": 0.0}, "down_units": ["observer"]}
    receipt, _ = run(audit, FakeHost(), Samples(HEALTHY, down, down))
    assert receipt["outcome"] == "aborted" and "observer" in receipt["abort_reason"]


def with_ids(**ids):
    return {**HEALTHY, "identities": ids}


def test_a_restarted_non_target_unit_aborts_at_once(audit):
    before = with_ids(observer=1_799_000_000.0, db=1_799_000_100.0)
    restarted = with_ids(observer=1_799_000_000.0, db=1_800_000_020.0)
    receipt, _ = run(audit, FakeHost(), Samples(before, before, restarted, then=restarted))
    assert receipt["outcome"] == "aborted"
    assert receipt["abort_reason"] == "non-target unit restarted (identity changed): db"
    assert receipt["watch_samples"] == 2 and receipt["fault_window"]["end"] - receipt["fault_window"]["start"] == 30


@pytest.mark.parametrize("later", [
    with_ids(observer=1_799_000_000.5),   # sub-second jitter
    with_ids(observer=None),              # stopped reporting: the down rule's job, not a restart
    with_ids(),                           # unit missing from the sample
])
def test_identity_jitter_or_a_missing_value_is_not_a_restart(audit, later):
    receipt, _ = run(audit, FakeHost(), Samples(with_ids(observer=1_799_000_000.0), then=later))
    assert receipt["outcome"] == "success" and receipt["abort_reason"] is None


def test_target_host_unreachable_twice_aborts_and_leaves_the_end_to_the_host(audit):
    host = FakeHost(lost=range(3, 99))  # reachable for preflight and arm, then gone
    receipt, _ = run(audit, host, Samples())
    assert receipt["outcome"] == "aborted"
    assert "10.50.1.231 unreachable over ssh on 2 polls" in receipt["abort_reason"]
    assert host.verbs()[:4] == ["identity", "arm", "identity", "identity"]
    assert receipt["watch_samples"] == 0  # no Prometheus wait on a poll whose host check already failed
    assert receipt["fault_window"]["end"] - receipt["fault_window"]["start"] < 60
    assert not receipt["revert"]["ok"] and "error" in receipt["identity_after"]
    finished = [e for e in audit.iter_events() if e.event_type == "inject_finished"]
    assert [e.outcome for e in finished] == ["aborted"] and "armed expiry" in finished[0].notes


def test_one_lost_ssh_poll_does_not_abort(audit):
    receipt, _ = run(audit, FakeHost(lost={3}), Samples())
    assert receipt["outcome"] == "success" and receipt["abort_reason"] is None


def test_revert_is_retried_and_an_unconfirmed_revert_is_partial(audit):
    receipt, _ = run(audit, FakeHost(revert_failures=1), Samples())
    assert receipt["outcome"] == "success" and receipt["revert"]["attempts"] == 2
    receipt, _ = run(AuditStore(audit.path.with_name("b.jsonl")), FakeHost(revert_failures=9), Samples())
    assert receipt["outcome"] == "partial" and not receipt["revert"]["ok"]


def test_blind_polls_do_not_abort(audit):
    class Flaky(Samples):
        def sample(self):
            if self.rows and self.rows[0] == "boom":
                self.rows.pop(0)
                raise OSError("prometheus timeout")
            return super().sample()
    receipt, _ = run(audit, FakeHost(), Flaky(HEALTHY, "boom", "boom", "boom"))
    assert receipt["outcome"] == "success"


def test_recovery_needs_traffic_and_records_every_poll(audit):
    # The 11-30 stop run: the restarting backend has no series for a while; that silence is not a recovery.
    silent = {"error_share": {"web": 0.0, "api": None}, "down_units": []}
    errors = {"error_share": {"web": 0.5, "api": 0.0}, "down_units": []}
    both = {"error_share": {"web": 0.0, "api": 0.0}, "down_units": []}
    rows = [both] * 5 + [errors, silent, silent]  # preflight + 4 watch polls, then recovery
    receipt, _ = run(audit, FakeHost(), Samples(*rows, then=both))
    recovery = receipt["recovery"]
    assert recovery["recovered"] and recovery["seconds"] == 7 * 15
    assert [p["at"] for p in recovery["polls"]] == [15, 30, 45, 60, 75, 90, 105]
    assert recovery["polls"][0]["problems"] == ["web errors 50.0%"]
    assert recovery["polls"][1]["problems"] == ["api no traffic"]
    assert recovery["polls"][1]["error_share"] == {"web": 0.0, "api": None}
    assert all(p["problems"] == [] for p in recovery["polls"][3:])


def test_recovery_that_never_sees_traffic_is_not_recovered(audit):
    silent = {"error_share": {"web": None}, "down_units": []}
    receipt, _ = run(audit, FakeHost(), Samples(*[HEALTHY] * 2, then=silent))  # preflight, then one poll with traffic
    assert receipt["outcome"] == "success"  # the fault itself ran and reverted cleanly
    assert not receipt["recovery"]["recovered"] and receipt["recovery"]["seconds"] == 300
    assert len(receipt["recovery"]["polls"]) == 20
    # the client went quiet mid-fault: the receipt says when it was last heard, for the verdict's user-impact line
    assert 0 < receipt["traffic_last_seen_s"] < PLAN["seconds"]
    from chaosgen.evaluation.host_fault_verdict import verdict_from_receipt
    report = verdict_from_receipt(receipt)
    assert report.metadata["resilience"] == "untested" and report.metadata["client_stopped"] is True
    assert f"last request was seen {receipt['traffic_last_seen_s']}s into the 60s fault" in report.checks[1].message


def test_ssh_argv_pins_host_keys_and_quotes_the_remote_command():
    seen = {}

    def runner(argv, **kw):
        seen["argv"] = argv
        return subprocess.CompletedProcess(argv, 0, 'noise\n{"reverted": true}\n', "")
    t = hx.SshTransport("10.50.1.231", "aio-chaos", jump_hosts=["ops@10.50.1.1"], runner=runner)
    assert t.call(["sudo", "-n", "/usr/local/sbin/aio-fault", "revert", RUN]) == {"reverted": True}
    argv = seen["argv"]
    assert "StrictHostKeyChecking=yes" in argv and "BatchMode=yes" in argv and "accept-new" not in " ".join(argv)
    assert argv[argv.index("-J") + 1] == "ops@10.50.1.1"
    assert argv[-2:] == ["--", f"sudo -n /usr/local/sbin/aio-fault revert {RUN}"]
    with pytest.raises(hx.TransportError):
        hx.SshTransport("h", "u", runner=lambda a, **k: subprocess.CompletedProcess(a, 255, "", "denied")).call(["x"])


def test_receipt_is_never_overwritten(tmp_path):
    receipt = {"run_id": RUN, "outcome": "success"}
    path = hx.save_receipt(receipt, tmp_path)
    assert json.loads(path.read_text())["outcome"] == "success"
    with pytest.raises(FileExistsError):
        hx.save_receipt(receipt, tmp_path)


def test_probe_reads_error_share_and_skips_the_target_unit():
    from chaosgen.ingestion import system_profiles
    from tests.test_host_evidence import plan12_host

    profile, _ = system_profiles.from_connect_profile("host", plan12_host())

    class Prom:
        def vector(self, query):
            if query.startswith("max(up"):
                return [{"value": [0, "0" if "10.50.1.230" in query else "1"]}]
            if "SERVER_ERROR" in query:
                return [{"value": [0, "0.5"]}]
            return [{"value": [0, "10"]}]
    sample = hx.PrometheusProbe(Prom(), profile, target_unit="frontend-host").sample()
    assert sample == {"error_share": {"backend-api": 0.05}, "down_units": [],
                      "identities": {"backend-jvm": 10.0, "backend-host": 10.0}}
    assert hx.PrometheusProbe(Prom(), profile, target_unit="backend-jvm").sample()["down_units"] == ["frontend-host"]



def test_probe_sees_nginx_502s_the_backend_never_counted():
    from chaosgen.ingestion import system_profiles
    from tests.test_host_evidence import NGINX, plan12_host

    profile, _ = system_profiles.from_connect_profile("host", plan12_host(
        entry_points=plan12_host()["telemetry"]["entry_points"] + [NGINX]))

    class Prom:  # backend stopped: its HTTP metrics are gone; nginx answers 502 to every request
        def vector(self, query):
            if "http_server_requests" in query:
                return []
            if "nginx_api_server_errors_total" in query or "nginx_api_requests_total" in query:
                return [{"value": [0, "0.0333"]}]
            return [{"value": [0, "1"]}]
    shares = hx.PrometheusProbe(Prom(), profile, target_unit="backend-jvm").sample()["error_share"]
    assert shares == {"backend-api": None, "frontend-nginx": 1.0}

def test_operator_halt_reverts_within_a_second(audit):
    clock = Clock()
    halt_at = clock.now + 20
    receipt = hx.execute(PLAN, transport=FakeHost(), probe=Samples(), audit=audit, actor="synthetic",
                         profile_id="0a3597336475", approved_by="owner", abort_error_percent=5,
                         clock=clock, sleep=clock.sleep, halted=lambda: clock.now >= halt_at)
    assert receipt["outcome"] == "aborted" and receipt["abort_reason"] == "operator halt"
    assert receipt["fault_window"]["end"] - receipt["fault_window"]["start"] <= 21


def test_access_log_recovery_is_kept_beside_the_polls(audit):
    seen = []

    def log_recovery(start, stopped, end):
        seen.append((start, stopped, end))
        return [{"access_log": "nginx", "first_clean_after_revert_s": 21}]
    receipt, _ = run(audit, FakeHost(), Samples(), log_recovery=log_recovery)
    [(start, stopped, end)] = seen
    window = receipt["fault_window"]
    assert (start, stopped) == (window["start"], window["end"]) and end - stopped == receipt["recovery"]["seconds"]
    assert receipt["recovery"]["access_logs"] == [{"access_log": "nginx", "first_clean_after_revert_s": 21}]


def test_unreadable_access_logs_do_not_change_the_outcome(audit):
    def broken(*_):
        raise OSError("loki timeout")
    receipt, _ = run(audit, FakeHost(), Samples(), log_recovery=broken)
    assert receipt["outcome"] == "success" and receipt["recovery"]["recovered"]
    assert receipt["recovery"]["access_logs"] == {"error": "access logs unreadable: OSError"}



def test_preflight_trusts_recent_traffic_when_the_last_minute_reads_empty(audit):
    quiet = {"error_share": {"web": None}, "down_units": []}

    class Slow(Samples):
        def __init__(self, recent):
            super().__init__(then=HEALTHY)
            self.rows, self.recent = [quiet], recent

        def recent_traffic(self, window="5m"):
            return self.recent
    receipt, _ = run(audit, FakeHost(), Slow(True))
    assert receipt["outcome"] == "success" and receipt["preflight"]["samples"] == 1
    quiet_probe = Slow(False)
    quiet_probe.then = quiet
    blocked, _ = run(audit, FakeHost(), quiet_probe)
    assert blocked["outcome"] == "blocked" and "no traffic" in " ".join(blocked["preflight"]["problems"])


def test_recent_traffic_window_comes_from_the_entry_points_own_rate():
    # a fixed 5 m let a later stage arm ~100 s after a 2 rpm client had stopped (scenarios df107f49, 4d2ea781)
    import math

    from chaosgen.ingestion import system_profiles
    from tests.test_host_evidence import plan12_host

    profile, _ = system_profiles.from_connect_profile("host", plan12_host())
    floor = 4 * profile.scrape_interval_seconds

    class Prom:
        def __init__(self, usual, recent):
            self.usual, self.recent, self.asked = usual, recent, []

        def vector(self, query):
            self.asked.append(query)
            value = self.usual if f"[{profile.baseline_hours}h]" in query else self.recent
            return [{"value": [0, str(value)]}] if value is not None else []

    def window(usual):
        return hx.PrometheusProbe(Prom(usual, 1), profile, "backend-jvm").traffic_window(profile.entry_points[0])
    two_rpm = 2 / 60
    assert window(two_rpm) == max(floor, math.ceil(hx.RECENT_TRAFFIC_REQUESTS / two_rpm))
    assert window(100.0) == floor                                  # busy: never shorter than four scrapes
    assert window(1e-4) == hx.RECENT_TRAFFIC_MAX_SECONDS           # nearly idle: never looser than before
    assert window(0) is None and window(None) is None

    probe = hx.PrometheusProbe(Prom(two_rpm, 0), profile, "backend-jvm")
    assert probe.recent_traffic() is False                         # usual traffic, but none in its recent window
    seconds = probe.traffic_windows[profile.entry_points[0].name]
    assert any(f"[{seconds}s]" in q for q in probe.prom.asked)
    assert hx.PrometheusProbe(Prom(two_rpm, 0.05), profile, "backend-jvm").recent_traffic() is True


class LoadHost(FakeHost):
    """A load fault's transport: answers like the wrapper and reports its own requests' error share per poll."""

    def __init__(self, shares):
        super().__init__()
        self.shares = list(shares)

    def live_error_share(self, run_id):
        assert run_id == RUN
        return self.shares.pop(0) if self.shares else 0.0


def test_load_failures_the_server_never_saw_abort_on_the_error_budget(audit):
    # S2 at 100 rps (run 9a4051ee): 3915 requests got no answer while nginx's own error share stayed under the limit
    receipt, _ = run(audit, LoadHost([0.0, 0.4, 0.4, 0.4]), Samples())
    assert receipt["outcome"] == "aborted" and receipt["abort_reason"].startswith("error share over 5")
    assert hx.LOAD_GENERATOR in receipt["abort_reason"] and receipt["load_error_share_peak"] == 0.4


def test_a_quiet_or_healthy_load_generator_never_aborts(audit):
    receipt, _ = run(audit, LoadHost([None, 0.0, 0.01, None]), Samples())
    assert receipt["outcome"] == "success" and receipt["abort_reason"] is None
