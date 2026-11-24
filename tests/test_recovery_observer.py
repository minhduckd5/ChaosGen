"""Post-removal gaps and transient reads remain bounded and fail closed."""
import json
import subprocess
from types import SimpleNamespace

import pytest

from chaosgen.lab import error_safety
from chaosgen.lab.recovery_observer import GapBudgetExceeded, RecoveryPhase, TransientReadError, instrumented_reads


class Clock:
    def __init__(self): self.value = 0.0
    def monotonic(self): return self.value
    def sleep(self, seconds): self.value += seconds


class Executor:
    def __init__(self, clock, outcomes):
        self.clock, self.outcomes, self.calls = clock, list(outcomes), 0
        self.control = SimpleNamespace(get_json=lambda *a: None, command=lambda *a, **k: {},
            workers_clear=lambda: True, kubectl=lambda *a: {'data': {'phase': 'idle', 'episode': '', 'worker': ''}},
            LOCK='synthetic')
    def observe(self, cells):
        self.calls += 1
        value, duration = self.outcomes.pop(0); self.clock.sleep(duration)
        if isinstance(value, Exception): raise value
        return {'passed': value}


def test_transient_retry_records_real_gap_and_restores_original_reads(tmp_path):
    clock = Clock(); ex = Executor(clock, [(True, 0), (TransientReadError('metadata_process_timeout'), 4), (True, 2)])
    original = ex.control.get_json; phase = RecoveryPhase(tmp_path, 'FOLLOWUP', clock=clock)
    assert phase.poll(ex, [], lambda: None)['passed']; clock.sleep(12)
    assert phase.poll(ex, [], lambda: None)['passed']
    assert phase.gaps == [{'start_monotonic': 0.0, 'end_monotonic': 18.0, 'seconds': 18.0}]
    events = [json.loads(x) for x in phase.path.read_text().splitlines()]
    assert [e['category'] for e in events if e['event'] == 'attempt'] == ['ok', 'TransientReadError', 'ok']
    assert ex.control.get_json is original and not hasattr(ex.control, '_post_removal_observation')


@pytest.mark.parametrize('reason', ['Stale raw frontend counter', 'Stale source clock', 'Insufficient per-series rate support'])
def test_known_missing_or_stale_support_is_bounded_gap(tmp_path, reason):
    clock = Clock(); ex = Executor(clock, [(True, 0), (ValueError(reason), 1), (True, 1)])
    phase = RecoveryPhase(tmp_path, 'FOLLOWUP', clock=clock); phase.poll(ex, [], lambda: None); clock.sleep(12)
    assert phase.poll(ex, [], lambda: None)['passed'] and len(phase.gaps) == 1
    assert reason in phase.path.read_text()


def test_gap_limit_counts_from_last_verified_not_only_retry_duration(tmp_path):
    clock = Clock(); ex = Executor(clock, [(True, 0), (TransientReadError('metadata_process_timeout'), 8)]*3)
    phase = RecoveryPhase(tmp_path, 'FOLLOWUP', clock=clock); phase.poll(ex, [], lambda: None)
    clock.sleep(23)
    with pytest.raises(GapBudgetExceeded): phase.poll(ex, [], lambda: None)
    assert ex.calls == 2


def test_third_gap_stops_and_two_gaps_are_recorded(tmp_path):
    clock = Clock(); ex = Executor(clock, [(True, 0), *[(TransientReadError('metadata_process_timeout'), 1), (True, 1)]*3])
    phase = RecoveryPhase(tmp_path, 'FOLLOWUP', clock=clock); phase.poll(ex, [], lambda: None)
    for _ in range(2):
        clock.sleep(12); assert phase.poll(ex, [], lambda: None)['passed']
    clock.sleep(12)
    with pytest.raises(GapBudgetExceeded): phase.poll(ex, [], lambda: None)
    assert len(phase.gaps) == 2


@pytest.mark.parametrize('exc', [ValueError('measured unhealthy'), ValueError('identity changed'), RuntimeError('unexpected')])
def test_measured_unhealthy_and_unknown_never_retry(tmp_path, exc):
    clock = Clock(); ex = Executor(clock, [(exc, 1), (True, 1)]); phase = RecoveryPhase(tmp_path, 'FOLLOWUP', clock=clock)
    with pytest.raises(type(exc)): phase.poll(ex, [], lambda: None)
    assert ex.calls == 1 and not phase.gaps


def test_uncertain_workers_or_lock_stop_before_health_poll(tmp_path):
    clock = Clock(); ex = Executor(clock, [(True, 0)]); ex.control.workers_clear = lambda: False
    with pytest.raises(ValueError, match='active worker'): RecoveryPhase(tmp_path, 'FOLLOWUP', clock=clock).poll(ex, [], lambda: None)
    assert ex.calls == 0


def test_three_failed_reads_open_gap_without_fabricating_success(tmp_path):
    clock = Clock(); ex = Executor(clock, [(True, 0)]+[(TransientReadError('metadata_process_timeout'), 1)]*3)
    phase = RecoveryPhase(tmp_path, 'FOLLOWUP', clock=clock); phase.poll(ex, [], lambda: None); clock.sleep(12)
    assert phase.poll(ex, [], lambda: None) is None
    assert phase.gap_start == 0 and not phase.gaps and ex.calls == 4


def test_exhausted_attempts_can_recover_within_one_measured_gap(tmp_path):
    clock = Clock(); ex = Executor(clock, [(True, 0)]+[(TransientReadError('metadata_process_timeout'), 1)]*3+[(True, 2)])
    phase = RecoveryPhase(tmp_path, 'FOLLOWUP', clock=clock); phase.poll(ex, [], lambda: None)
    clock.sleep(12); assert phase.poll(ex, [], lambda: None) is None
    clock.sleep(12); assert phase.poll(ex, [], lambda: None)['passed']
    assert len(phase.gaps) == 1 and phase.gaps[0]['seconds'] == 29


def test_recovery_metadata_deadline_does_not_change_default(monkeypatch):
    calls = []
    def run(args, **kwargs):
        calls.append((args, kwargs)); return SimpleNamespace(returncode=0, stdout=b'uid|k3s-worker1|containerd://abc|true|0|\n', stderr=b'')
    monkeypatch.setattr(error_safety.subprocess, 'run', run)
    identity = {'service': 'recommendationservice', 'namespace': 'default'}
    error_safety.target_metadata(identity, 'k3s-worker1')
    error_safety.target_metadata(identity, 'k3s-worker1', api_timeout=5, process_timeout=8, classify_transient=True)
    assert '--request-timeout=1s' in calls[0][0] and calls[0][1]['timeout'] == 5
    assert '--request-timeout=5s' in calls[1][0] and calls[1][1]['timeout'] == 8


def test_metadata_timeout_is_classified_only_when_enabled(monkeypatch):
    def run(*args, **kwargs): raise subprocess.TimeoutExpired(['kubectl'], 8)
    monkeypatch.setattr(error_safety.subprocess, 'run', run)
    identity = {'service': 'recommendationservice', 'namespace': 'default'}
    with pytest.raises(subprocess.TimeoutExpired): error_safety.target_metadata(identity, 'k3s-worker1')
    with pytest.raises(TransientReadError): error_safety.target_metadata(identity, 'k3s-worker1', classify_transient=True)


def test_metadata_oversize_and_auth_errors_are_never_transient(monkeypatch):
    identity = {'service': 'recommendationservice', 'namespace': 'default'}
    for response in [SimpleNamespace(returncode=1, stdout=b'x'*4097, stderr=b'i/o timeout'),
                     SimpleNamespace(returncode=1, stdout=b'', stderr=b'forbidden: i/o timeout')]:
        monkeypatch.setattr(error_safety.subprocess, 'run', lambda *a, **k: response)
        with pytest.raises(ValueError):
            error_safety.target_metadata(identity, 'k3s-worker1', classify_transient=True)


@pytest.mark.parametrize(('stdout', 'stderr', 'reason'), [
    (b'x'*4097, b'i/o timeout', 'Target metadata output exceeds budget'),
    (b'', b'forbidden: i/o timeout', 'Target metadata access denied'),
    (b'', b'context deadline exceeded', 'Target metadata request timed out'),
    (b'', b'other failure with private details', 'Target metadata nonzero exit (unclassified)'),
])
def test_armed_metadata_failure_has_safe_specific_reason(monkeypatch, stdout, stderr, reason):
    calls = []

    def run(args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(returncode=1, stdout=stdout, stderr=stderr)

    monkeypatch.setattr(error_safety.subprocess, 'run', run)
    with pytest.raises(ValueError) as exc:
        error_safety.target_metadata({'service': 'recommendationservice'}, 'k3s-worker1')
    assert str(exc.value) == reason
    assert len(calls) == 1
    assert '--request-timeout=1s' in calls[0][0] and calls[0][1]['timeout'] == 5
    expected = {
        'Target metadata access denied': 'access_denied',
        'Target metadata request timed out': 'request_timeout',
        'Target metadata nonzero exit (unclassified)': 'unclassified',
    }
    if reason in expected:
        diagnostic = exc.value.metadata_failure
        assert set(diagnostic) == {'category', 'returncode', 'elapsed_seconds'}
        assert diagnostic['category'] == expected[reason]
        assert diagnostic['returncode'] == 1
        assert diagnostic['elapsed_seconds'] >= 0


@pytest.mark.parametrize(('failures', 'expected_calls'), [
    ([b'context deadline exceeded'], 2),
    ([b'i/o timeout', b'i/o timeout'], 2),
    ([b'forbidden: i/o timeout'], 1),
    ([b'unknown transport failure'], 1),
])
def test_memory_chain_retries_only_a_confirmed_metadata_timeout(monkeypatch, failures, expected_calls):
    calls = []

    def run(args, **kwargs):
        calls.append(kwargs['timeout'])
        assert '--request-timeout=1s' in args
        if len(calls) <= len(failures):
            return SimpleNamespace(returncode=1, stdout=b'', stderr=failures[len(calls)-1])
        return SimpleNamespace(returncode=0, stdout=b'uid|k3s-worker1|containerd://abc|true|0|\n', stderr=b'')

    monkeypatch.setattr(error_safety.subprocess, 'run', run)
    identity = {'service': 'adservice'}
    if expected_calls > len(failures):
        target, _, attempts = error_safety.retry_metadata_timeout(identity, 'k3s-worker1')
        assert target['uid'] == 'uid' and attempts == 2
    else:
        with pytest.raises(ValueError):
            error_safety.retry_metadata_timeout(identity, 'k3s-worker1')
    assert len(calls) == expected_calls and calls[0] == 5
    if len(calls) == 2:
        assert 1 <= calls[1] <= 5


def test_memory_chain_has_no_retry_without_time_for_an_api_request(monkeypatch):
    times = iter([0, 0, 4.1, 4.1])
    monkeypatch.setattr(error_safety.time, 'monotonic', lambda: next(times))
    calls = []

    def run(*args, **kwargs):
        calls.append(kwargs['timeout'])
        return SimpleNamespace(returncode=1, stdout=b'', stderr=b'context deadline exceeded')

    monkeypatch.setattr(error_safety.subprocess, 'run', run)
    with pytest.raises(ValueError, match='request timed out'):
        error_safety.retry_metadata_timeout({'service': 'adservice'}, 'k3s-worker1')
    assert calls == [5]


def test_armed_snapshot_failure_is_safe_for_the_abort_receipt(monkeypatch):
    from chaosgen.lab.counted_session import failure_diagnostic

    monkeypatch.setattr(error_safety.subprocess, 'run', lambda *a, **k: SimpleNamespace(
        returncode=7, stdout=b'', stderr=b'private endpoint details'))
    control = SimpleNamespace(
        healthy=lambda *a: None, health_query=lambda _: 'synthetic',
        get_json=lambda *a: {'status': 'success', 'data': {'resultType': 'vector', 'result': []}},
    )
    error_safety.install(control, SimpleNamespace())
    with pytest.raises(ValueError, match=r'category=unclassified, exit=7, elapsed=') as caught:
        control.snapshot({'service': 'recommendationservice'}, 'k3s-worker1', {})
    assert 'private endpoint details' not in str(caught.value)
    assert len(str(caught.value)) <= 160
    diagnostic = failure_diagnostic(caught.value)
    assert diagnostic['reason'] == 'Target metadata nonzero exit (unclassified)'
    assert diagnostic['metadata_failure'] == caught.value.metadata_failure
    caught.value.metadata_failure = {'category': 'private endpoint details', 'returncode': 7, 'elapsed_seconds': 0.2}
    assert failure_diagnostic(caught.value)['reason'] == 'UNCLASSIFIED'


def test_worker_read_timeout_is_bounded_and_does_not_expose_payload(monkeypatch, tmp_path):
    from chaosgen.lab import recovery_observer
    clock = Clock(); ex = Executor(clock, [])
    def run(*args, **kwargs):
        assert kwargs['timeout'] == 8
        raise subprocess.TimeoutExpired(['ssh', 'private-argument'], 8)
    monkeypatch.setattr(recovery_observer.subprocess, 'run', run)
    events = []
    with instrumented_reads(ex.control, events.append):
        with pytest.raises(TransientReadError):
            ex.control.command(['ssh', '-o', 'ConnectTimeout=2'], payload={'private': 'not-for-logs'})
    assert events[-1]['category'] == 'transient_timeout'
    assert 'private' not in json.dumps(events)


def test_slow_success_alone_cannot_hide_overlong_unobserved_interval(tmp_path):
    clock = Clock(); ex = Executor(clock, [(True, 0), (True, 19)])
    phase = RecoveryPhase(tmp_path, 'FOLLOWUP', clock=clock); phase.poll(ex, [], lambda: None)
    clock.sleep(12)
    with pytest.raises(GapBudgetExceeded, match='interval exceeded'): phase.poll(ex, [], lambda: None)


@pytest.mark.parametrize('retry_result', ['clear', 'timeout', 'active', 'busy_lock'])
def test_frontend_inventory_timeout_rechecks_workers_and_lock(tmp_path, retry_result):
    clock = Clock()
    ex = Executor(clock, [(True, 0)])
    attempts = iter(['timeout', retry_result])
    lock_reads = []

    def inventory(args, **kwargs):
        result = next(attempts)
        assert kwargs['timeout'] == 8 and 'ConnectTimeout=5' in args
        if result == 'timeout':
            clock.sleep(8)
            raise subprocess.TimeoutExpired(args, 8)
        return result != 'active'

    ex.control.command = inventory
    ex.control.workers_clear = lambda: ex.control.command([
        'ssh', '-o', 'ConnectTimeout=2', 'worker', 'sudo /opt/chaosgen-lab/lab_resource_guard.py inventory'])

    def lock(*args, **kwargs):
        lock_reads.append(True)
        return {'data': {'phase': 'active' if retry_result == 'busy_lock' else 'idle', 'episode': '', 'worker': ''}}

    ex.control.kubectl = lock
    phase = RecoveryPhase(tmp_path, 'FOLLOWUP', clock=clock, retry_inventory=True)
    if retry_result == 'clear':
        assert phase.poll(ex, [], lambda: None)['passed']
        assert phase.restarted_at == 8 and not phase.gaps
    else:
        with pytest.raises((ValueError, TimeoutError)):
            phase.poll(ex, [], lambda: None)
        assert phase.restarted_at is None and ex.calls == 0
    assert not phase.retry_inventory
    assert len(lock_reads) == int(retry_result in {'clear', 'busy_lock'})


def test_unhealthy_signal_is_checked_before_missing_counter_can_be_a_gap(monkeypatch):
    def get_json(path, params):
        tick = params['time']; signals = {'p95': 2, 'errors': 0, 'traffic': 1, 'ready': 1,
            'ready_count': 12, 'count_support': 2, 'bucket_support': 2,
            'count_clock': tick, 'bucket_clock': tick, 'kube_clock': tick}
        return {'status': 'success', 'data': {'resultType': 'vector', 'result': [
            {'metric': {'signal': name}, 'value': [tick, str(value)]} for name, value in signals.items()]}}
    def original_healthy(value, now, identity, baseline):
        if value['signals']['p95'] >= 1: raise ValueError('Frontend/traffic/readiness safety threshold failed')
    control = SimpleNamespace(get_json=get_json, health_query=lambda _: 'synthetic', healthy=original_healthy,
        _post_removal_observation=True, _recovery_baselines={}, _recovery_event=lambda *a: None)
    monkeypatch.setattr(error_safety, 'target_metadata', lambda *a, **k: ({'ready': True}, 0.1))
    calls = []
    monkeypatch.setattr(error_safety, 'fetch', lambda *a: calls.append(a))
    error_safety.install(control, SimpleNamespace())
    with pytest.raises(ValueError, match='safety threshold'):
        control.snapshot({'service': 'recommendationservice'}, 'k3s-worker1', {'otel-collector': 30, 'kube-state-metrics': 30})
    assert not calls


def test_missing_signal_never_hides_measured_unhealthy_state():
    from chaosgen.lab.error_safety import check_recovery_signals
    intervals = {'otel-collector': 30, 'kube-state-metrics': 30}
    with pytest.raises(ValueError, match='safety threshold'):
        check_recovery_signals({'ready': 0}, 100, intervals, 100)
    with pytest.raises(TransientReadError, match='health_sample_missing'):
        check_recovery_signals({'ready': 1}, 100, intervals, 100)


def test_disappearing_error_series_is_unknown_not_zero(monkeypatch):
    def get_json(path, params):
        tick = params['time']; signals = {'p95': .02, 'errors': 0, 'traffic': 1, 'ready': 1,
            'ready_count': 12, 'count_support': 2, 'bucket_support': 2,
            'count_clock': tick, 'bucket_clock': tick, 'kube_clock': tick}
        return {'status': 'success', 'data': {'resultType': 'vector', 'result': [
            {'metric': {'signal': name}, 'value': [tick, str(value)]} for name, value in signals.items()]}}
    control = SimpleNamespace(get_json=get_json, health_query=lambda _: 'synthetic', healthy=lambda *a: None,
        _post_removal_observation=True, _recovery_baselines={}, _recovery_event=lambda *a: None)
    error_safety.install(control, SimpleNamespace())
    control._frontend_series_inventory = {'ok': '200', 'error': '500'}
    monkeypatch.setattr(error_safety, 'target_metadata', lambda *a, **k: ({'ready': True}, 0.1))
    monkeypatch.setattr(error_safety, 'fetch', lambda *a: ([{'series_sha256': 'ok', 'status': '200'}], {}))
    def counts(series, tick):
        return {'policy': error_safety.VERSION, 'slow': {'total': 900, 'failed': 0, 'span_seconds': 300},
                'fast': {'total': 400, 'failed': 0, 'span_seconds': 120}}
    monkeypatch.setattr(error_safety, 'counts', counts)
    with pytest.raises(TransientReadError, match='counter_series_missing') as caught:
        control.snapshot({'service': 'recommendationservice'}, 'k3s-worker1', {'otel-collector': 30, 'kube-state-metrics': 30})
    assert caught.value.support['missing_series_count'] == 1
    assert caught.value.support['five_xx_series_observed'] is False
    assert control._frontend_series_inventory == {'ok': '200', 'error': '500'}
    def unhealthy_counts(series, tick):
        value = counts(series, tick); value['slow']['failed'] = 10; return value
    monkeypatch.setattr(error_safety, 'counts', unhealthy_counts)
    with pytest.raises(ValueError, match='error safety threshold'):
        control.snapshot({'service': 'recommendationservice'}, 'k3s-worker1', {'otel-collector': 30, 'kube-state-metrics': 30})


def test_unclassified_transient_exception_is_fatal_and_not_logged_verbatim(tmp_path):
    clock = Clock(); ex = Executor(clock, [(TransientReadError('synthetic-private'), 0), (True, 0)])
    phase = RecoveryPhase(tmp_path, 'FOLLOWUP', clock=clock)
    with pytest.raises(TransientReadError): phase.poll(ex, [], lambda: None)
    assert ex.calls == 1 and 'synthetic-private' not in phase.path.read_text()


def test_empty_counter_matrix_is_transient_only_after_removal():
    body = {'status': 'success', 'data': {'resultType': 'matrix', 'result': []}}
    control = SimpleNamespace(get_json=lambda *a: body, _frontend_series_inventory={'expected': '500'})
    with pytest.raises(ValueError, match='counters unavailable'):
        error_safety.fetch(control, 0, 100)
    control._post_removal_observation = True
    with pytest.raises(TransientReadError, match='counter_series_missing'):
        error_safety.fetch(control, 0, 100)


def test_armed_snapshot_does_not_update_or_enforce_inventory(monkeypatch):
    def get_json(path, params):
        return {'status': 'success', 'data': {'resultType': 'vector', 'result': [
            {'metric': {'signal': 'p95'}, 'value': [params['time'], '.02']}]}}
    control = SimpleNamespace(get_json=get_json, health_query=lambda _: 'synthetic', healthy=lambda *a: True)
    error_safety.install(control, SimpleNamespace())
    control._frontend_series_inventory = {'prior': '500'}
    monkeypatch.setattr(error_safety, 'target_metadata', lambda *a: ({'ready': True}, 0.1))
    monkeypatch.setattr(error_safety, 'fetch', lambda *a: ([{'series_sha256': 'new', 'status': '200'}], {}))
    monkeypatch.setattr(error_safety, 'counts', lambda *a: {'policy': error_safety.VERSION})
    assert control.snapshot({'service': 'recommendationservice'}, 'k3s-worker1', {})['target']['ready']
    assert control._frontend_series_inventory == {'prior': '500'}


def test_soak_command_guard_allows_only_named_read_operations():
    import shlex
    from scripts.soak_recovery_observer import allowed_command, SESSION_MEMORY_READ
    hosts = {'k3s-worker1': '10.50.1.211', 'k3s-worker2': '10.50.1.212'}
    ssh = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes', '-o', 'ConnectTimeout=5', 'vagrant@10.50.1.211']
    assert allowed_command(ssh+['sudo -n python3 -I -S -B /opt/chaosgen-lab/lab_resource_guard.py inventory'], hosts)
    assert allowed_command(ssh+['sudo -n python3 -I -S -B -c '+shlex.quote(SESSION_MEMORY_READ)], hosts)
    assert not allowed_command(ssh+['sudo -n python3 -I -S -B /opt/chaosgen-lab/lab_resource_guard.py run'], hosts)
    assert allowed_command(['kubectl', '--request-timeout=5s', '--context', 'default', '--namespace',
                            'chaosgen-lab-rehearsal', 'get', 'configmap', 'lab-resource-global', '-o', 'json'], hosts)
    assert not allowed_command(['kubectl', '--request-timeout=5s', '--context', 'default', '--namespace',
                                'chaosgen-lab-rehearsal', 'delete', 'configmap', 'lab-resource-global', '-o', 'json'], hosts)
