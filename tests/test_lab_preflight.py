"""Read-only qualification and observer gates, using only synthetic transports."""
import ast
import json
import shlex
from pathlib import Path
from types import SimpleNamespace

import pytest

from chaosgen.lab import approved_bridge as module
from tests.test_lab_chain_offline import create_bridge, FakeExecutor


def synthetic_clock(passed=True, offset=0, uncertainty=.1):
    return {'passed': passed, 'selected': {'worker_minus_operator_seconds': offset,
        'uncertainty_seconds': uncertainty, 'operator_start_unix': 1000, 'monotonic_start': 500}}


def gated_bridge(tmp_path):
    bridge = create_bridge(tmp_path)
    pack = bridge.pack
    pack.update(preflight_directory=str(tmp_path / 'preflight'), observer_directory=str(tmp_path / 'observer'))
    bridge.pack_path.write_text(json.dumps(pack))
    bridge = module.Bridge(bridge.pack_path, module.pin(bridge.pack_path), bridge.directory)
    return bridge


def preflight_receipt(bridge, *, finished=1000, passed=True):
    directory = Path(bridge.pack['preflight_directory']); directory.mkdir()
    module.write(directory / 'result.json', {'run_id': bridge.pack['run_id'], 'pack_sha256': bridge.sha256,
                                           'passed': passed, 'finished_unix': finished})


def observer_receipt(bridge, phase='OBSERVING', updated=1000):
    directory = Path(bridge.pack['observer_directory']); directory.mkdir(exist_ok=True)
    module.write(directory / 'ready.json', {'run_id': bridge.pack['run_id'], 'pack_sha256': bridge.sha256,
                                          'phase': phase, 'updated_unix': updated})


@pytest.mark.parametrize('passed,finished', [(False, 1000), (True, 900), (True, 1002)])
def test_no_approval_without_fresh_passing_preflight(tmp_path, passed, finished):
    bridge = gated_bridge(tmp_path); preflight_receipt(bridge, finished=finished, passed=passed)
    with pytest.raises(ValueError): bridge.approve('synthetic-owner', now=1001)
    assert not bridge.directory.exists()


@pytest.mark.parametrize('phase,updated', [('STOPPED', 1000), ('OBSERVING', 990)])
def test_observer_gate_does_not_consume_approval(tmp_path, monkeypatch, phase, updated):
    bridge = gated_bridge(tmp_path); preflight_receipt(bridge); bridge.approve('synthetic-owner', now=1000)
    observer_receipt(bridge, phase, updated); monkeypatch.setattr(module.time, 'time', lambda: 1001)
    executor = FakeExecutor()
    with pytest.raises(ValueError): bridge.start(executor, now=1001)
    assert executor.runs == 0 and not (bridge.directory / 'started.json').exists()


def test_observer_loss_during_admission_prevents_arm(tmp_path, monkeypatch):
    bridge = gated_bridge(tmp_path); preflight_receipt(bridge); bridge.approve('synthetic-owner', now=1000)
    observer_receipt(bridge); monkeypatch.setattr(module.time, 'time', lambda: 1001)
    class LostObserver(FakeExecutor):
        def prepare(self, *args): observer_receipt(bridge, 'STOPPED', 1001)
    executor = LostObserver()
    with pytest.raises(ValueError): bridge.start(executor, now=1001)
    assert executor.runs == 0
    assert json.loads((bridge.directory / 'state.json').read_text())['phase'] == 'FAILED_RECONCILE'


def test_qualified_start_with_observer(tmp_path, monkeypatch):
    bridge = gated_bridge(tmp_path); preflight_receipt(bridge); bridge.approve('synthetic-owner', now=1000)
    observer_receipt(bridge); monkeypatch.setattr(module.time, 'time', lambda: 1001)
    executor = FakeExecutor(); bridge.start(executor, now=1001)
    assert executor.runs == 1


@pytest.mark.parametrize('offset,occupied', [(0, False), (2, False), (0, True)])
def test_preflight_reuses_reads_and_saves_failed_clock(tmp_path, monkeypatch, offset, occupied):
    executor = object.__new__(module.RehearsedExecutor); calls = []
    executor.first = SimpleNamespace(validate_pack=lambda pack: None,
                                    calm_history=lambda *args: {'synthetic': True})
    def command(args, *, payload, timeout):
        calls.append(payload)
        assert shlex.split(args[-1])[-1] == module.READ_ONLY_PROBE
        return {'worker_unix_seconds': 1000.2 + offset + (len(calls)-1), 'ntp_synchronized': True,
                'inventory': [], 'read_only': True}
    executor.control = SimpleNamespace(HOSTS={'k3s-worker1': 'synthetic-1', 'k3s-worker2': 'synthetic-2'},
        LOCK='synthetic-lock', scrape_intervals=lambda: {}, command=command,
        kubectl=lambda *args: {'data': {'phase': 'active' if occupied else 'idle', 'episode': '', 'worker': ''}})
    monkeypatch.setattr(executor, 'measure_clock', lambda *args: synthetic_clock(not offset))
    wall, mono = iter([1000, 1000.4, 1001, 1001.4]), iter([500, 500.4, 501, 501.4])
    monkeypatch.setattr(module.time, 'time', lambda: next(wall))
    monkeypatch.setattr(module.time, 'monotonic', lambda: next(mono))
    pack = {'gate_b': {'identity': {'synthetic': True}, 'node': 'k3s-worker2', 'helper_sha256': 'synthetic'}}
    if offset or occupied:
        with pytest.raises(ValueError): executor.preflight(pack, tmp_path)
    else:
        executor.preflight(pack, tmp_path)
        assert len(calls) == 2 and calls[0]['identity'] is None and calls[1]['identity'] == {'synthetic': True}
    if offset:
        saved = json.loads((tmp_path / 'k3s-worker1-readback.json').read_text())
        assert saved['worker_minus_operator_seconds'] == pytest.approx(2)
        assert saved['roundtrip_seconds'] == pytest.approx(.4)
        assert len(calls) == 2
        assert (tmp_path / 'k3s-worker2-readback.json').exists()
        assert json.loads((tmp_path / 'workers-summary.json').read_text())['passed'] is False
    if occupied: assert not calls


def test_worker1_transport_failure_does_not_hide_worker2(tmp_path, monkeypatch):
    executor = object.__new__(module.RehearsedExecutor); calls = []
    executor.first = SimpleNamespace(validate_pack=lambda pack: None, calm_history=lambda *args: {})
    def command(args, **kwargs):
        calls.append(args)
        if len(calls) == 1: raise RuntimeError('synthetic worker1 transport failure')
        return {'worker_unix_seconds': 1000, 'ntp_synchronized': True, 'inventory': []}
    executor.control = SimpleNamespace(HOSTS={'k3s-worker1': 'synthetic1', 'k3s-worker2': 'synthetic2'},
        LOCK='synthetic', scrape_intervals=lambda: {}, command=command,
        kubectl=lambda *args: {'data': {'phase': 'idle', 'episode': '', 'worker': ''}})
    monkeypatch.setattr(module.time, 'time', lambda: 1000)
    monkeypatch.setattr(module.time, 'monotonic', lambda: 1000)
    monkeypatch.setattr(executor, 'measure_clock', lambda *args: synthetic_clock())
    pack = {'gate_b': {'identity': {}, 'node': 'k3s-worker2', 'helper_sha256': 'synthetic'}}
    with pytest.raises(ValueError): executor.preflight(pack, tmp_path)
    assert len(calls) == 2
    assert json.loads((tmp_path / 'k3s-worker2-readback.json').read_text())['checks']['clock_estimate'] is True
    summary = json.loads((tmp_path / 'workers-summary.json').read_text())
    assert summary['failures'][0] == {'worker': 'k3s-worker1', 'exception_type': 'RuntimeError'}
    assert summary['passed'] is False


def test_remote_probe_contains_no_state_write_or_mutating_helper_call():
    tree = ast.parse(module.READ_ONLY_PROBE)
    denied = {'mkdir', 'write_text', 'write_bytes', 'unlink', 'chmod', 'chown', 'replace', 'write_json', 'secure_root'}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute): assert node.func.attr not in denied
            if isinstance(node.func, ast.Subscript) and isinstance(node.func.slice, ast.Constant):
                assert node.func.slice.value not in denied | {'run', 'cleanup', 'heartbeat'}


def test_cli_preflight_never_creates_approval_directory(tmp_path, monkeypatch):
    from scripts import lab_chain_owner as cli
    bridge = gated_bridge(tmp_path)
    monkeypatch.setattr(module, 'RehearsedExecutor', lambda: SimpleNamespace(preflight=lambda pack, directory: None))
    monkeypatch.setattr('sys.argv', ['owner', 'preflight', '--pack', str(bridge.pack_path), '--sha256', bridge.sha256,
        '--run-directory', str(bridge.directory), '--owner-approved'])
    assert cli.main() == 0
    assert not bridge.directory.exists()
    result = json.loads((Path(bridge.pack['preflight_directory']) / 'result.json').read_text())
    assert result['passed'] and result['pack_sha256'] == bridge.sha256


def test_failed_admission_preserves_actual_clock_values(tmp_path, monkeypatch):
    executor = object.__new__(module.RehearsedExecutor)
    executor.first = SimpleNamespace(validate_pack=lambda pack: None,
        calm_history=lambda *args: {'synthetic': True}, STAGE='synthetic-stage')
    executor.control = SimpleNamespace(HOSTS={'k3s-worker1': 'synthetic1', 'k3s-worker2': 'synthetic2'}, LOCK='synthetic-lock',
        scrape_intervals=lambda: {}, workers_clear=lambda: True,
        kubectl=lambda *args: {'data': {'phase': 'idle', 'episode': '', 'worker': ''}},
        command=lambda *args, **kwargs: {'worker_unix_seconds': 1002.2, 'ntp_synchronized': True})
    ticks = iter([1000, 1000.4]); monkeypatch.setattr(module.time, 'time', lambda: next(ticks))
    mono = iter([500, 500.4]); monkeypatch.setattr(module.time, 'monotonic', lambda: next(mono))
    measured = []
    def clock(worker, *args):
        measured.append(worker)
        return {'passed': False, 'synthetic': True}
    monkeypatch.setattr(executor, 'measure_clock', clock)
    pack = {'gate_b': {'identity': {}, 'node': 'k3s-worker2', 'helper_sha256': 'synthetic'}}
    with pytest.raises(ValueError): executor.prepare(pack, tmp_path, lambda: False)
    value = json.loads((tmp_path / 'admission-clock.json').read_text())
    assert value['roundtrip_seconds'] == pytest.approx(.4)
    assert value['worker_minus_operator_seconds'] == pytest.approx(2)
    assert measured == ['k3s-worker1', 'k3s-worker2']
    assert json.loads((tmp_path / 'admission-clocks.json').read_text())['workers']['k3s-worker1']['passed'] is False


def clock_transport(monkeypatch, *, offsets=None, rtts=None, bad_index=None, clock_step=False):
    executor = object.__new__(module.RehearsedExecutor)
    rtts = rtts or [1.25, .25, .25, .5, .75]
    offsets = offsets or [1.2, .6, .1, .2, .1]
    wall, mono, replies = [], [], []
    for index, (rtt, offset) in enumerate(zip(rtts, offsets)):
        began = 1000 + 10 * index + (1 if clock_step and index >= 2 else 0)
        wall.extend([began, began + rtt]); mono.extend([500 + 10 * index, 500 + 10 * index + rtt])
        replies.append({'worker_unix_seconds': began + rtt / 2 + offset, 'wall_resolution_seconds': 1e-9})
    wall, mono = iter(wall), iter(mono)
    monkeypatch.setattr(module.time, 'time', lambda: next(wall))
    monkeypatch.setattr(module.time, 'monotonic', lambda: next(mono))
    monkeypatch.setattr(module.time, 'get_clock_info', lambda name: SimpleNamespace(resolution=1e-9))
    calls = []
    def command(args, *, timeout):
        index = len(calls); calls.append(args)
        assert shlex.split(args[-1])[-1] == module.CLOCK_PROBE and timeout == 4
        value = replies[index]
        if index == bad_index: value.pop('wall_resolution_seconds')
        return value
    executor.control = SimpleNamespace(HOSTS={'synthetic': 'synthetic-host'}, command=command)
    return executor, calls


def test_min_rtt_not_min_offset_and_earliest_tie(monkeypatch, tmp_path):
    executor, calls = clock_transport(monkeypatch)
    result = executor.measure_clock('synthetic', tmp_path, 'test')
    assert len(calls) == 5 and all(call == calls[0] for call in calls)
    assert result['selected']['index'] == 2
    assert result['first_clock_only_sample']['worker_minus_operator_seconds'] == pytest.approx(1.2)
    assert result['absolute_offset_upper_bound_seconds'] == pytest.approx(.725, abs=1e-7)
    assert result['passed'] and len(list(tmp_path.glob('*sample-*.json'))) == 5


@pytest.mark.parametrize('changes', [
    {'rtts': [2.1] * 5}, {'bad_index': 2},
    {'offsets': [float('nan')] * 5}, {'clock_step': True},
])
def test_clock_uncertainty_invalid_samples_and_steps_fail_closed(monkeypatch, tmp_path, changes):
    executor, calls = clock_transport(monkeypatch, **changes)
    result = executor.measure_clock('synthetic', tmp_path, 'test')
    assert len(calls) == 5 and result['passed'] is False


def test_clock_transport_failure_is_saved_without_replacement_probe(monkeypatch, tmp_path):
    executor = object.__new__(module.RehearsedExecutor); calls = []
    monkeypatch.setattr(module.time, 'time', lambda: 1000)
    monkeypatch.setattr(module.time, 'monotonic', lambda: 500)
    def command(*args, **kwargs):
        calls.append(args)
        if len(calls) == 2: raise RuntimeError('synthetic transport failure')
        return {'worker_unix_seconds': 1000, 'wall_resolution_seconds': 1e-9}
    executor.control = SimpleNamespace(HOSTS={'synthetic': 'host'}, command=command)
    result = executor.measure_clock('synthetic', tmp_path, 'test')
    assert len(calls) == 5 and result['passed'] is False
    assert result['samples'][1]['exception_type'] == 'RuntimeError'


def test_admission_uses_new_estimator_despite_legacy_offset(monkeypatch, tmp_path):
    executor = object.__new__(module.RehearsedExecutor)
    executor.first = SimpleNamespace(validate_pack=lambda pack: None, calm_history=lambda *args: {}, STAGE='stage')
    executor.control = SimpleNamespace(HOSTS={'one': 'host1', 'synthetic': 'host2'}, LOCK='lock', scrape_intervals=lambda: {},
        workers_clear=lambda: True, kubectl=lambda *args: {'data': {'phase': 'idle', 'episode': '', 'worker': ''}},
        command=lambda *args, **kwargs: {'worker_unix_seconds': 1002.2, 'ntp_synchronized': True})
    wall, mono = iter([1000, 1000.4]), iter([500, 500.4])
    monkeypatch.setattr(module.time, 'time', lambda: next(wall))
    monkeypatch.setattr(module.time, 'monotonic', lambda: next(mono))
    monkeypatch.setattr(executor, 'measure_clock', lambda *args: synthetic_clock())
    pack = {'gate_b': {'identity': {}, 'node': 'synthetic', 'helper_sha256': 'synthetic'}}
    executor.prepare(pack, tmp_path, lambda: False)
    assert json.loads((tmp_path / 'admission-clock.json').read_text())['worker_minus_operator_seconds'] == pytest.approx(2)


def test_large_absolute_offset_is_metadata_only(monkeypatch, tmp_path):
    executor, calls = clock_transport(monkeypatch, offsets=[100] * 5)
    result = executor.measure_clock('synthetic', tmp_path, 'test')
    assert result['passed'] and not result['legacy_laptop_gate_passed']
    assert result['operator_utc_status'] == 'uncorrected' and len(calls) == 5


@pytest.mark.parametrize('offset,uncertainty,ntp,expected', [
    (.05, .1, True, True), (.9, .1, True, False), (.05, .6, True, False), (.05, .1, False, False),
])
def test_relative_worker_gate_includes_both_uncertainties(offset, uncertainty, ntp, expected):
    clocks = {'one': synthetic_clock(offset=100, uncertainty=uncertainty),
              'two': synthetic_clock(offset=100+offset, uncertainty=uncertainty)}
    result = module.clock_relation(clocks, {'one': True, 'two': ntp})
    assert result['passed'] is expected


def test_relative_gate_rejects_operator_step_between_batches():
    clocks = {'one': synthetic_clock(), 'two': synthetic_clock()}
    clocks['two']['selected']['operator_start_unix'] += 1
    assert not module.clock_relation(clocks, {'one': True, 'two': True})['passed']
