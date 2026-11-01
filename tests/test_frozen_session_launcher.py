"""Fake-clock scheduled launch never substitutes an anchor or bypasses cancellation."""
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest


def module():
    source = Path(__file__).resolve().parents[1]/'scripts/launch_frozen_lab_session.py'
    spec = importlib.util.spec_from_file_location('frozen_launcher_test', source)
    value = importlib.util.module_from_spec(spec); spec.loader.exec_module(value); return value


@pytest.mark.parametrize('mode,count',[('gate-c-amended7',7),('gate-d',8)])
def test_review_only_supports_separately_frozen_c_and_d_without_dispatch(tmp_path,monkeypatch,mode,count):
    value=module();calls=[]
    pack={'mode':mode,'not_before_unix':100,'evidence_directory':str(tmp_path/'run'),
          'freeze':{'anchor':'2026-11-02T15:30:00+07:00'},'cells':[{}]*count}
    monkeypatch.setattr(value,'reviewed_pack',lambda *args:pack)
    monkeypatch.setattr(value.subprocess,'Popen',lambda *args,**kwargs:calls.append(args))
    monkeypatch.setattr(value.sys,'argv',['launcher','--pack',str(tmp_path/'pack.json'),'--sha256','0'*64,
        '--owner','synthetic','--until','2026-11-02T21:00:00+07:00'])
    assert value.main()==0 and calls==[] and not (tmp_path/'run').exists()


def test_any_stop_alert_runs_on_separate_thread_with_fake_windows_ui(monkeypatch, tmp_path):
    import ctypes
    from chaosgen.lab import stop_alert
    value = module(); calls = []; spawned = []
    monkeypatch.setattr(stop_alert.sys, 'platform', 'win32')
    monkeypatch.setattr(ctypes, 'windll', SimpleNamespace(user32=SimpleNamespace(
        MessageBoxW=lambda *args: calls.append(args))), raising=False)
    monkeypatch.setattr(stop_alert.subprocess, 'Popen', lambda args, **kw: spawned.append((args, kw)) or SimpleNamespace(pid=123))
    value.alert_stopped(tmp_path)
    value.alert_stopped(tmp_path)
    stop_alert.show_dialog(tmp_path)
    assert len(spawned) == 1 and spawned[0][1]['stdin'] == stop_alert.subprocess.DEVNULL
    assert len(calls) == 1 and 'stopped' in calls[0][2]


def test_wait_until_exact_frozen_anchor_without_network(tmp_path):
    value = module(); now = [100]
    clock = SimpleNamespace(time=lambda: now[0], monotonic=lambda: now[0],
        sleep=lambda seconds: now.__setitem__(0, now[0]+seconds))
    value.wait_anchor(105, 20000, tmp_path/'cancel.json', clock=clock)
    assert now[0] == 105


@pytest.mark.parametrize('case', ['cancel', 'late', 'window', 'step', 'nonfinite'])
def test_unsafe_schedules_stop_without_dispatch(tmp_path, case):
    value = module(); now = [100]
    cancel = tmp_path/'cancel.json'
    if case == 'cancel': cancel.write_text('{}')
    clock = SimpleNamespace(time=lambda: now[0], monotonic=lambda: 100 if case == 'step' else now[0],
        sleep=lambda seconds: now.__setitem__(0, now[0]+seconds))
    anchor = 0 if case == 'late' else float('nan') if case == 'nonfinite' else 105
    until = 1000 if case == 'window' else 20000
    with pytest.raises((ValueError, PermissionError)):
        value.wait_anchor(anchor, until, cancel, clock=clock)


def test_normal_gradual_slew_does_not_look_like_an_abrupt_clock_step(tmp_path):
    value = module(); wall, mono = [100.], [100.]
    def sleep(seconds):
        wall[0] += seconds*1.001; mono[0] += seconds
    clock = SimpleNamespace(time=lambda: wall[0], monotonic=lambda: mono[0], sleep=sleep)
    value.wait_anchor(300, 30000, tmp_path/'cancel.json', clock=clock)
    assert wall[0] >= 300 and wall[0]-mono[0] > .1


def test_suspend_past_anchor_refuses_instead_of_starting_with_wrong_time_match(tmp_path):
    value = module(); now = [100]
    clock = SimpleNamespace(time=lambda: now[0], monotonic=lambda: now[0],
        sleep=lambda seconds: now.__setitem__(0, now[0]+120))
    with pytest.raises(ValueError, match='anchor missed'):
        value.wait_anchor(105, 30000, tmp_path/'cancel.json', clock=clock)


def test_scheduled_cancel_is_forwarded_after_controller_dispatch(tmp_path, monkeypatch):
    value = module(); output = tmp_path/'run'
    pack = {'mode': 'gate-c-amended7', 'not_before_unix': 100, 'evidence_directory': str(output),
            'session_id': 'synthetic', 'freeze': {'anchor': '2026-10-31T11:30:00+07:00'}, 'cells': []}
    monkeypatch.setattr(value, 'reviewed_pack', lambda *a: pack)
    monkeypatch.setattr(value, 'wait_anchor', lambda *a: None)
    monkeypatch.setattr(value, 'time', SimpleNamespace(sleep=lambda *a: None))
    class Child:
        pid = 123
        def __init__(self, *a, **k):
            output.mkdir(); self.calls = 0
            (output/'session.json').write_text(json.dumps({'phase': 'PRE_CALM'}))
            (tmp_path/'launch-cancel.json').write_text('{}')
        def poll(self):
            self.calls += 1
            if self.calls == 1: return None
            assert (output/'cancel.json').exists()
            (output/'session.json').write_text(json.dumps({'phase': 'STOPPED_NO_RESUME'})); return 2
        def wait(self): return 2
    monkeypatch.setattr(value.subprocess, 'Popen', Child)
    monkeypatch.setattr(value.sys, 'argv', ['launcher', '--pack', str(tmp_path/'pack.json'), '--sha256', '0'*64,
        '--owner-approved', '--owner', 'synthetic', '--until', '2099-01-01T00:00:00+00:00'])
    assert value.main() == 2
    record = json.loads((tmp_path/'launcher/result.json').read_bytes())
    assert record['cancel_forwarded'] and record['status'] == 'STOPPED_NO_RETRY'
    assert 'faults_dispatched' not in record


def test_parent_cancel_marker_stops_scheduler_before_observation(tmp_path):
    from chaosgen.lab.counted_session import CountedSession
    from tests.test_counted_session import cells, Clock, FakeExecutor
    (tmp_path/'launch-cancel.json').write_text('{}')
    clock = Clock(); executor = FakeExecutor(clock)
    runner = CountedSession('gate-c', cells(), tmp_path/'run', clock=clock)
    with pytest.raises(ValueError): runner.run(executor, owner_approved=True)
    assert not executor.starts and all(row['status'] == 'NOT_RUN' for row in runner.state['cells'])


def test_executor_sees_both_owner_and_launcher_cancellation(tmp_path):
    from chaosgen.lab.counted_executor import CountedExecutor
    executor = CountedExecutor.__new__(CountedExecutor)
    executor.review = {'evidence_directory': str(tmp_path/'run')}
    assert not executor.cancelled()
    (tmp_path/'launch-cancel.json').write_text('{}')
    assert executor.cancelled()


def test_launcher_failure_cancels_instead_of_orphaning_controller(tmp_path, monkeypatch):
    value = module(); output = tmp_path/'run'
    pack = {'mode': 'gate-c-amended7', 'not_before_unix': 100, 'evidence_directory': str(output),
            'session_id': 'synthetic', 'freeze': {'anchor': '2026-10-31T11:30:00+07:00'}, 'cells': []}
    monkeypatch.setattr(value, 'reviewed_pack', lambda *a: pack)
    monkeypatch.setattr(value, 'wait_anchor', lambda *a: None)
    class Child:
        pid, returncode = 123, None
        def __init__(self, *a, **k): output.mkdir()
        def poll(self): raise RuntimeError('synthetic launcher failure')
    monkeypatch.setattr(value.subprocess, 'Popen', Child)
    monkeypatch.setattr(value.sys, 'argv', ['launcher', '--pack', str(tmp_path/'pack.json'), '--sha256', '0'*64,
        '--owner-approved', '--owner', 'synthetic', '--until', '2099-01-01T00:00:00+00:00'])
    with pytest.raises(RuntimeError): value.main()
    assert (tmp_path/'launch-cancel.json').exists()
    assert json.loads((tmp_path/'launcher/result.json').read_bytes())['status'] == 'STOPPED_NO_RETRY'


def test_uncertain_cleanup_alert_identifies_matching_console_without_live_ui(tmp_path, monkeypatch):
    import sys
    value = module(); messages = []
    fake = SimpleNamespace(windll=SimpleNamespace(user32=SimpleNamespace(
        MessageBoxW=lambda handle, message, title, flags: messages.append((message, title)) or 1)))
    monkeypatch.setitem(sys.modules, 'ctypes', fake)
    monkeypatch.setattr(value, 'sys', SimpleNamespace(platform='win32'))
    value.alert_owner('gate-c-attempt-03', 'k3s-worker1', tmp_path)
    assert len(messages) == 1 and 'k3s-worker1' in messages[0][0]
    assert 'Do not clear the lock' in messages[0][0]


def test_known_cleanup_suppresses_urgent_alert_but_missing_proof_requires_console(tmp_path, monkeypatch):
    value = module(); calls = []; directory = tmp_path/'launcher'; directory.mkdir()
    state = {'reconciliation_required': True, 'active_slot': 'gate-c-attempt-03', 'cells': [{'status': 'UNKNOWN'}]}
    pack = {'evidence_directory': str(tmp_path/'run'), 'cells': [{'slot': 'gate-c-attempt-03', 'worker': 'k3s-worker1'}]}
    monkeypatch.setattr(value, 'alert_owner', lambda *args: calls.append(args))
    assert value.reconcile_alert(state, pack, directory)
    assert calls[0][1] == 'k3s-worker1'
    receipt = tmp_path/'run/gate-c-attempt-03/control/receipt.json'; receipt.parent.mkdir(parents=True)
    receipt.write_text(json.dumps({'cleanup_confirmed': True, 'global_lock_released': True}))
    assert not value.reconcile_alert(state, pack, directory) and len(calls) == 1


def test_quick_controller_exit_still_alerts_on_unconfirmed_cleanup(tmp_path, monkeypatch):
    value = module(); output = tmp_path/'run'; calls = []
    pack = {'mode': 'gate-c-amended7', 'not_before_unix': 100, 'evidence_directory': str(output),
            'session_id': 'synthetic', 'freeze': {'anchor': '2026-10-31T11:30:00+07:00'},
            'cells': [{'slot': 'gate-c-attempt-03', 'worker': 'k3s-worker1'}]}
    monkeypatch.setattr(value, 'reviewed_pack', lambda *a: pack)
    monkeypatch.setattr(value, 'wait_anchor', lambda *a: None)
    monkeypatch.setattr(value, 'alert_owner', lambda *a: calls.append(a))
    class Child:
        pid, returncode = 123, 2
        def __init__(self, *a, **k):
            output.mkdir(); (output/'session.json').write_text(json.dumps({'phase': 'STOPPED_NO_RESUME',
                'reconciliation_required': True, 'active_slot': 'gate-c-attempt-03', 'cells': [{'status': 'UNKNOWN'}]}))
        def poll(self): return 2
        def wait(self): return 2
    monkeypatch.setattr(value.subprocess, 'Popen', Child)
    monkeypatch.setattr(value.sys, 'argv', ['launcher', '--pack', str(tmp_path/'pack.json'), '--sha256', '0'*64,
        '--owner-approved', '--owner', 'synthetic', '--until', '2099-01-01T00:00:00+00:00'])
    assert value.main() == 2 and len(calls) == 1 and calls[0][1] == 'k3s-worker1'
