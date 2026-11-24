"""Synthetic source clocks/counters and fake transports; never contacts the lab."""
import copy
from datetime import datetime, timezone
import json
from types import SimpleNamespace

import pytest

from chaosgen.lab import error_safety as e
from chaosgen.lab import counted_executor as c
from tests.test_counted_session import cells, Clock


def raw_body():
    labels = {'job': 'otel-collector', 'instance': 'otel-collector:8889',
              'service_namespace': 'default', 'service_name': 'frontend', 'http_response_status_code': '200'}
    ticks = list(range(0, 631, 15))
    return {'status': 'success', 'data': {'resultType': 'matrix', 'result': [
        {'metric': {**labels, 'sample_kind': kind}, 'values': [[tick, str(tick//30*60 if kind == 'count' else tick//30*30)] for tick in ticks]}
        for kind in ('count', 'clock')]}}


def decision(slow_n=600, slow_e=0, fast_n=240, fast_e=0):
    return {'policy': e.VERSION, 'slow': {'total': slow_n, 'failed': slow_e, 'span_seconds': 300},
            'fast': {'total': fast_n, 'failed': fast_e, 'span_seconds': 120}}


def test_native_counters_use_actual_shared_source_endpoints_not_rate_extrapolation():
    counts = e.counts(e.decode(raw_body()), 630)
    assert counts['slow']['total'] == 600 and counts['fast']['total'] == 240
    assert counts['slow']['failed'] == 0 and counts['slow']['span_seconds'] == 300
    assert counts['slow']['sources'][0]['start_counter'] == 660
    assert e.require_safe(counts)


@pytest.mark.parametrize('samples, condition, nearest_span', [
    ([(390, 0), (420, 1), (630, 3)], 'no_start_sample', None),
    ([(298.999, 0), (330.010, 1), (630.001, 3)], 'nearest_start_too_old', 331.002),
])
def test_incomplete_interval_diagnostic_is_bounded_and_still_stops(samples, condition, nearest_span):
    series = [{'series_sha256': 'a'*64, 'status': '500', 'samples': samples}]
    with pytest.raises(e.CounterIntervalError, match='Incomplete raw frontend interval') as caught:
        e.counts(series, 630.5)
    support = caught.value.support
    assert support['condition'] == condition and support['window'] == 'slow'
    assert support['series_sha256'] == 'a'*64 and support['status'] == '500'
    assert support['sample_count'] == len(samples)
    if nearest_span is None:
        assert support['nearest_span_seconds'] is None
    else:
        assert support['nearest_span_seconds'] == pytest.approx(nearest_span)
    assert set(support) == {'window', 'required_seconds', 'series_sha256', 'status',
        'evaluation_epoch', 'sample_count', 'oldest_source_epoch', 'latest_source_epoch',
        'latest_age_seconds', 'nearest_start_source_epoch', 'nearest_span_seconds',
        'max_source_gap_seconds', 'condition'}


def test_interval_support_survives_session_failure_without_counter_values(tmp_path):
    from chaosgen.lab.counted_session import CountedSession
    from tests.test_counted_session import FakeExecutor
    class Executor(FakeExecutor):
        def observe(self, selected):
            e.counts([{'series_sha256': 'b'*64, 'status': '500',
                       'samples': [(390, 123456789), (630, 123456790)]}], 630)
    clock = Clock(); runner = CountedSession('gate-c', cells(), tmp_path/'run', clock=clock)
    with pytest.raises(e.CounterIntervalError):
        runner.run(Executor(clock), owner_approved=True)
    text = (runner.directory/'session.json').read_text()
    record = json.loads(text)
    assert record['phase'] == 'STOPPED_NO_RESUME'
    assert record['diagnostic']['counter_support']['condition'] == 'no_start_sample'
    assert '123456789' not in text and '123456790' not in text


def test_incomplete_followup_stops_before_next_cell(tmp_path):
    from chaosgen.lab.counted_session import CountedSession
    from tests.test_counted_session import FakeExecutor
    class Executor(FakeExecutor):
        def observe(self, selected):
            if self.starts:
                e.counts([{'series_sha256': 'b'*64, 'status': '500',
                           'samples': [(390, 0), (630, 1)]}], 630)
            return super().observe(selected)
    clock = Clock(); executor = Executor(clock)
    runner = CountedSession('gate-c', cells(), tmp_path/'run', clock=clock)
    with pytest.raises(e.CounterIntervalError):
        runner.run(executor, owner_approved=True)
    state = json.loads((runner.directory/'session.json').read_bytes())
    assert state['phase'] == 'STOPPED_NO_RESUME' and state['failed_phase'] == 'FOLLOWUP'
    assert state['cells'][0]['status'] == 'EXECUTED' and len(executor.starts) == 1
    assert all(cell['status'] == 'NOT_RUN' for cell in state['cells'][1:])


def test_small_scrape_jitter_at_fast_interval_boundary_is_supported():
    # Real source timestamps can drift just beyond the 30-second scrape interval.
    points = [(300.0, 0), (330.0, 60), (360.001, 120), (390.001, 180),
              (420.001, 240), (450.001, 300), (480.0, 360), (510.002, 420),
              (540.001, 480), (570.001, 540), (600.001, 600), (630.001, 660)]
    result = e.counts([{'series_sha256': 'c'*64, 'status': '200', 'samples': points}], 630.5)
    assert result['fast']['span_seconds'] == pytest.approx(150.001)
    assert result['slow']['span_seconds'] == pytest.approx(300.001)
    assert e.require_safe(result)
    too_old = [(478.999 if t == 480.0 else t, n) for t, n in points]
    with pytest.raises(e.CounterIntervalError) as caught:
        e.counts([{'series_sha256': 'c'*64, 'status': '200', 'samples': too_old}], 630.5)
    assert caught.value.support['window'] == 'fast'
    assert caught.value.support['nearest_span_seconds'] == pytest.approx(151.002)
    result['fast']['span_seconds'] = 151.001
    with pytest.raises(ValueError): e.require_safe(result)


@pytest.mark.parametrize('value', [decision(499), decision(600, 6), decision(600, 0, 150, 3),
                                  decision(600, 0, 0), decision(600, -1), decision(600, 601)])
def test_minimum_volume_exact_thresholds_and_bad_counts_fail_closed(value):
    with pytest.raises(ValueError): e.require_safe(value)


def test_single_error_and_below_burst_threshold_do_not_trip_and_no_rounding():
    assert e.require_safe(decision(500, 1, 158, 1))
    assert e.require_safe(decision(600, 5, 151, 3))
    with pytest.raises(ValueError): e.require_safe(decision(500.0))


@pytest.mark.parametrize('change', ['reset', 'gap', 'stale', 'clock', 'fractional', 'duplicate', 'labels', 'missing'])
def test_source_quality_is_not_silently_repaired(change):
    body = raw_body()
    if change == 'reset':
        for point in body['data']['result'][0]['values'][-3:]: point[1] = '0'
    elif change == 'gap':
        for row in body['data']['result']: row['values'] = [p for p in row['values'] if not 360 <= p[0] <= 450]
    elif change == 'stale':
        for row in body['data']['result']: row['values'] = row['values'][:-6]
    elif change == 'clock': body['data']['result'][1]['values'][-1][1] = '700'
    elif change == 'fractional': body['data']['result'][0]['values'][-1][1] = '3.5'
    elif change == 'duplicate': body['data']['result'].append(copy.deepcopy(body['data']['result'][0]))
    elif change == 'labels': body['data']['result'][0]['metric']['message'] = 'synthetic-denied'
    elif change == 'missing': body['data']['result'].pop()
    with pytest.raises(ValueError): e.counts(e.decode(body), 630)


def test_binding_replaces_only_ratio_decision_and_retains_original_evidence(monkeypatch):
    snapshot = {'collected_at': 630, 'signals': {'errors': .02}, 'target': {}}
    checked = []
    def get_json(path, params):
        if path.endswith('query_range'): return raw_body()
        return {'status': 'success', 'data': {'resultType': 'vector', 'result': [
            {'metric': {'signal': 'errors'}, 'value': [630, '.02']}]}}
    control = SimpleNamespace(healthy=lambda value, *a: checked.append(value) or True,
        get_json=get_json, health_query=lambda *a: 'synthetic')
    monkeypatch.setattr(e, 'target_metadata', lambda *a: ({}, .01))
    monkeypatch.setattr(e, 'time', SimpleNamespace(time=lambda: 630))
    first = SimpleNamespace(calm_history=None)
    e.install(control, first)
    observed = control.snapshot({'service': 'recommendationservice'}, 'k3s-worker1', {})
    assert observed['signals']['errors'] == .02 and observed['error_counts']['slow']['total'] == 600
    assert control.healthy(observed, 630, {}, {})
    assert checked[0]['signals']['errors'] == 0 and observed['signals']['errors'] == .02
    bad = copy.deepcopy(observed); bad['error_counts']['slow']['failed'] = 6
    with pytest.raises(ValueError): control.healthy(bad, 630, {}, {})
    assert len(checked) == 1


def test_target_metadata_separates_api_deadline_from_process_budget(monkeypatch):
    calls = []
    def run(args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(returncode=0, stdout=('uid|k3s-worker1|containerd://'+'a'*64+'|true|1|\n').encode())
    monkeypatch.setattr(e.subprocess, 'run', run)
    target, elapsed = e.target_metadata({'service': 'recommendationservice', 'namespace': 'default'}, 'k3s-worker1')
    assert target['ready'] and target['restarts'] == 1 and elapsed >= 0
    assert '--request-timeout=1s' in calls[0][0] and calls[0][1]['timeout'] == 5
    assert any(arg.startswith('jsonpath=') for arg in calls[0][0])
    with pytest.raises(ValueError): e.target_metadata({'service': 'other-business', 'namespace': 'default'}, 'k3s-worker1')
    assert len(calls) == 1


@pytest.mark.parametrize('kind', ['error', 'duplicate', 'wrong_node', 'oversize'])
def test_bad_target_metadata_never_becomes_healthy(monkeypatch, kind):
    row = 'uid|k3s-worker1|containerd://'+'a'*64+'|true|1|\n'
    if kind == 'duplicate': row += row
    if kind == 'wrong_node': row = row.replace('k3s-worker1', 'k3s-worker2')
    if kind == 'oversize': row = 'x'*4097
    monkeypatch.setattr(e.subprocess, 'run', lambda *a, **k: SimpleNamespace(returncode=int(kind == 'error'), stdout=row.encode(), stderr=b''))
    with pytest.raises(ValueError): e.target_metadata({'service': 'recommendationservice'}, 'k3s-worker1')


def one_cell():
    cell = copy.deepcopy(cells()[1]); cell['slot'] = 'memory-qualification-attempt-01'
    return [cell]


def test_memory_qualification_cannot_expand_or_be_counted():
    selected = one_cell()
    assert c.qualification_cells('memory-qualification', selected)
    for key, value in [('kind', 'cpu'), ('dose', 'low'), ('duration_seconds', 30), ('service', 'paymentservice')]:
        changed = copy.deepcopy(selected); changed[0]['identity'][key] = value
        with pytest.raises(ValueError): c.qualification_cells('memory-qualification', changed)
    with pytest.raises(ValueError): c.qualification_cells('gate-c', selected)
    with pytest.raises(ValueError): c.qualification_cells('memory-qualification', selected*2)


def test_qualification_scheduler_preserves_labels_and_cleanup_failure(tmp_path):
    class Executor:
        def __init__(self, clock, cleanup): self.clock, self.cleanup = clock, cleanup
        def observe(self, selected): return {'passed': len(selected) == 1}
        def admit(self, cell, directory): return {'passed': True, 'identity_sha256': c.identity_hash(cell['identity'])}
        def execute(self, identity, worker, output):
            self.start = self.clock.monotonic(); self.clock.sleep(120)
            return {'episode': identity['episode'], 'completed': True,
                    'cleanup_confirmed': self.cleanup, 'global_lock_released': self.cleanup}
        def labels(self, cell, receipt):
            stamp = lambda n: datetime.fromtimestamp(1793300000+n, timezone.utc).isoformat()
            return {**{k: cell['identity'][k] for k in ('episode', 'service', 'pod_uid', 'kind', 'dose')},
                    'schema': 'lab-actual-fault-label/2', 'clock_contract': 'lab-source-clock/2', 'counted': False,
                    'onset_monotonic': self.start, 'removed_monotonic': self.start+120,
                    'onset_utc': stamp(self.start), 'removed_utc': stamp(self.start+120)}
    for cleanup in (True, False):
        clock = Clock(); runner = c.MemoryQualificationSession('memory-qualification', one_cell(), tmp_path/str(cleanup), clock=clock)
        if cleanup:
            assert runner.run(Executor(clock, cleanup), owner_approved=True)['phase'] == 'COMPLETE'
        else:
            with pytest.raises(ValueError): runner.run(Executor(clock, cleanup), owner_approved=True)
            state = json.loads((tmp_path/str(cleanup)/'session.json').read_bytes())
            assert state['phase'] == 'STOPPED_NO_RESUME'
