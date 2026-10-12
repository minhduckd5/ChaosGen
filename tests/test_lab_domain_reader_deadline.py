import json
from pathlib import Path
import sys

import psutil
import pytest

from chaosgen.ingestion.lab_domain_reader_deadline import DeadlineFailure, supervise


def command(tmp_path, mode):
    assert getattr(sys, "_repository_synthetic_guard", False), "Owned children require the isolated repository runner"
    run = Path(sys._repository_synthetic_run)
    marker = tmp_path / (mode + ".json")
    argv = [sys.executable, "-I", "-S", str(Path(__file__).resolve().parents[1] / "scripts/reader_deadline_fixture.py"),
            "--fixture-child", str(run), mode, str(marker)]
    return argv, marker


def test_owned_worker_success_and_reap(tmp_path):
    argv, marker = command(tmp_path, "ok")
    output, evidence = supervise(argv, seconds=3)
    assert json.loads(output) == {"synthetic": True}
    assert evidence["reaped"] and evidence["owned_tree_cleanup"]
    identity = json.loads(marker.read_text())
    assert identity["network_denied"] and not psutil.pid_exists(identity["pid"])
    (tmp_path / "success-evidence.json").write_text(json.dumps(evidence))


@pytest.mark.parametrize("mode,reason", [("hang", "deadline"), ("tree", "deadline"), ("flood", "output_limit"), ("exit", "worker_failure")])
def test_owned_failure_is_bounded_sanitized_and_tree_reaped(tmp_path, mode, reason):
    argv, marker = command(tmp_path, mode)
    budget = 5 if mode == "tree" else 2
    with pytest.raises(DeadlineFailure) as caught:
        supervise(argv, seconds=budget, stdout_limit=16384)
    failure = caught.value
    assert failure.reason == reason and "CANARY" not in str(failure)
    assert failure.evidence["reaped"] and failure.evidence["owned_tree_cleanup"]
    assert failure.evidence["elapsed_seconds"] < budget + 1
    identity = json.loads(marker.read_text())
    assert identity["network_denied"] and not psutil.pid_exists(identity["pid"])
    if mode == "tree":
        descendant = json.loads(marker.with_suffix(".descendant.json").read_text())
        assert descendant["network_denied"] and not psutil.pid_exists(descendant["pid"])
    (tmp_path / "failure-evidence.json").write_text(json.dumps(failure.evidence))


@pytest.mark.parametrize("seconds", [0, -1, 121, float("nan"), True])
def test_invalid_budget_never_dispatches(seconds):
    with pytest.raises(ValueError):
        supervise(["forbidden"], seconds=seconds)


def test_supervisor_refuses_unbounded_or_multiline_input():
    with pytest.raises(ValueError):
        supervise(["forbidden"], payload=b"two\nlines")
    with pytest.raises(ValueError):
        supervise(["forbidden"], stdout_limit=2**20 + 1)
