"""Desktop GUI uses the same two gates as the web: approving a script never injects."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QObject  # noqa: E402

from chaosgen.gui.controller import AppController  # noqa: E402
from chaosgen.schemas.faults import ChaosExperiment, scenario_content_id  # noqa: E402
from chaosgen.storage.run_queue import queue_info  # noqa: E402


class _FakeOrchestrator:
    def __init__(self):
        self.pending_experiments = [ChaosExperiment(
            name="cart-kill", target={"type": "service", "name": "cart", "namespace": "default"},
            faults=[{"fault_type": "process_kill"}])]
        self.calls = []

    def set_audit_context(self, **kwargs):
        pass

    def approve_script(self, index, *, expected_scenario_id):
        self.calls.append(("approve_script", index, expected_scenario_id))
        exp = self.pending_experiments[index]
        exp._queue = {**queue_info(exp), "approved_id": expected_scenario_id}
        return {"approved": True, "injected": False}

    def arm_and_run(self, index, *, expected_scenario_id):
        self.calls.append(("arm_and_run", index, expected_scenario_id))
        return {"ran": True}


@pytest.fixture
def controller():
    controller = AppController.__new__(AppController)
    QObject.__init__(controller)
    controller.orchestrator = _FakeOrchestrator()
    controller._workers = []
    controller._actor_prompt = None
    controller.ensure_audit_actor = lambda: True
    controller._spawn = lambda worker: worker.run()
    return controller


def test_approve_never_arms(controller):
    assert not controller.is_script_approved(0)
    assert controller.approve_script(0, "cart-kill") == (True, "")
    assert [call[0] for call in controller.orchestrator.calls] == ["approve_script"]
    assert controller.is_script_approved(0)


def test_arm_passes_the_identity_of_the_shown_script(controller):
    controller.approve_script(0, "cart-kill")
    assert controller.arm_and_run(0, "cart-kill") == (True, "")
    expected = scenario_content_id(controller.orchestrator.pending_experiments[0])
    assert controller.orchestrator.calls[-1] == ("arm_and_run", 0, expected)


@pytest.mark.parametrize("index, name", [(0, "other-script"), (3, "cart-kill")])
def test_a_changed_queue_is_refused_before_any_call(controller, index, name):
    for action in (controller.approve_script, controller.arm_and_run):
        ok, reason = action(index, name)
        assert not ok and "queue changed" in reason
    assert controller.orchestrator.calls == []
