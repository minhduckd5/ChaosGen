from pathlib import Path
import subprocess
from types import SimpleNamespace
import uuid

import pytest

from chaosgen.lab import counted_executor, error_safety, telemetry_export
from chaosgen.lab.counted_admission import load_rehearsed


def cell():
    uid = str(uuid.uuid4())
    return {'slot': 'cpu-demo-attempt-01', 'worker': 'k3s-worker2', 'identity': {
        'episode': str(uuid.uuid4()), 'service': 'redis-cart', 'kind': 'cpu', 'namespace': 'default',
        'dose': 'low', 'duration_seconds': 120, 'cpu_limit_cores': .125, 'memory_limit_bytes': 256 * 2**20,
        'pod_uid': uid, 'container_id': 'a'*64, 'scope': 'pod',
        'target_cgroup': '/sys/fs/cgroup/kubepods.slice/kubepods-burstable.slice/kubepods-burstable-pod'
                         + uid.replace('-', '_') + '.slice',
    }}


def test_redis_exact_scope_and_cap():
    request = cell()
    assert counted_executor.cpu_demo_cells(counted_executor.CPU_DEMO_MODE, [request]) == [request]
    guard = load_rehearsed('lab_resource_guard')
    identity = request['identity']
    accepted = guard.validate_request({**identity, 'app_pid': 2, 'app_start_ticks': 1})
    assert guard.dose_limits(accepted['cpu_limit_cores'], accepted['memory_limit_bytes'], accepted['dose'])['cpu_quota_us'] == 625
    assert 'redis-cart' in counted_executor.SESSION_STAGE
    assert 'redis-cart' in Path(telemetry_export.__file__).read_text(encoding='utf-8')


@pytest.mark.parametrize(('field', 'value'), [
    ('kind', 'memory'), ('dose', 'full'), ('duration_seconds', 30), ('cpu_limit_cores', .25),
    ('memory_limit_bytes', 128 * 2**20), ('namespace', 'other'), ('scope', 'container'),
])
def test_redis_guard_refuses_alternate_profile(field, value):
    guard = load_rehearsed('lab_resource_guard')
    identity = {**cell()['identity'], field: value}
    with pytest.raises(ValueError):
        guard.validate_request({**identity, 'app_pid': 2, 'app_start_ticks': 1})


def test_redis_wrong_worker_refused_before_io(tmp_path, monkeypatch):
    request = cell()
    request['worker'] = 'k3s-worker1'
    with pytest.raises(ValueError):
        counted_executor.cpu_demo_cells(counted_executor.CPU_DEMO_MODE, [request])
    control = load_rehearsed('lab_safety_control')
    monkeypatch.setattr(control, 'scrape_intervals', lambda: pytest.fail('Worker mismatch reached network'))
    with pytest.raises(ValueError, match='controller profile'):
        control.execute(request['identity'], request['worker'], tmp_path/'controller')
    monkeypatch.setattr(error_safety.subprocess, 'run', lambda *a, **k: pytest.fail('Worker mismatch reached kubectl'))
    with pytest.raises(ValueError, match='metadata scope'):
        error_safety.target_metadata(request['identity'], request['worker'])


def test_redis_metadata_keeps_timeout_and_known_binding(monkeypatch):
    identity = cell()['identity']
    response = (f'{identity["pod_uid"]}|k3s-worker2|containerd://{identity["container_id"]}|true|0|\n').encode()

    def kubectl(args, **kwargs):
        assert 'app=redis-cart' in args and '--request-timeout=1s' in args
        assert kwargs['timeout'] == 5
        return SimpleNamespace(returncode=0, stdout=response, stderr=b'')

    monkeypatch.setattr(subprocess, 'run', kubectl)
    target, _ = error_safety.target_metadata(identity, 'k3s-worker2')
    assert target['uid'] == identity['pod_uid'] and target['ready'] is True


def test_redis_export_requires_email_series_only_for_the_email_trial(tmp_path):
    services = ('recommendationservice', 'paymentservice', 'productcatalogservice', 'shippingservice', 'redis-cart')

    def get_json(path, params):
        query = params['query']
        assert 'redis-cart' in query
        metrics = ('container_network_receive_bytes_total', 'container_network_transmit_bytes_total') if 'network_' in query else (
            'container_cpu_system_seconds_total', 'container_cpu_usage_seconds_total', 'container_cpu_user_seconds_total',
            'container_memory_usage_bytes', 'container_memory_working_set_bytes',
        )
        rows = [{'metric': {'namespace': 'default', 'pod': service + '-synthetic', 'source_metric': metric},
                 'values': [[0, '1'], [60, '2']]} for service in services for metric in metrics]
        return {'status': 'success', 'data': {'resultType': 'matrix', 'result': rows}}

    result = telemetry_export.export_session(SimpleNamespace(get_json=get_json), tmp_path/'redis', 0, 60,
                                             include_redis=True)
    assert result['status'] == 'EXPORTED'
    assert all('redis-cart' not in query for query in telemetry_export.QUERIES.values())
