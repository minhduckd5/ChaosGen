import pytest

from tests.test_lab_resource_guard import module, request


@pytest.mark.parametrize(('pod_quota', 'app_quota', 'allowed'), [
    ('13000 100000', '13000 100000', True),
    ('12500 100000', '13000 100000', False),
    ('13000 100000', '14000 100000', False),
    ('max 100000', '13000 100000', False),
])
def test_redis_uses_exact_effective_quota_without_raising_helper_cap(monkeypatch, tmp_path, pod_quota, app_quota, allowed):
    guard = module()
    item = request()
    item.update(service='redis-cart', dose='low', duration_seconds=120,
                cpu_limit_cores=.125, memory_limit_bytes=256*2**20)
    monkeypatch.setattr(guard, 'CGROUP', tmp_path)
    target = tmp_path/('kubepods-burstable-pod'+item['pod_uid'].replace('-', '_')+'.slice')
    container = target/('cri-containerd-'+item['container_id']+'.scope')
    container.mkdir(parents=True)
    item['target_cgroup'] = str(target)
    for name, value in {'cgroup.subtree_control':'cpu memory pids', 'cgroup.procs':'',
                        'cpu.max':pod_quota, 'memory.max':str(256*2**20), 'memory.current':'1024'}.items():
        (target/name).write_text(value)
    (container/'cpu.max').write_text(app_quota)
    original = guard.Path.read_text

    def read(path, *args, **kwargs):
        if path.as_posix() == '/proc/500/cgroup':
            return '0::/'+target.name+'/'+container.name+'\n'
        return original(path, *args, **kwargs)

    monkeypatch.setattr(guard.Path, 'read_text', read)
    monkeypatch.setattr(guard, 'start_ticks', lambda pid: 42)
    if allowed:
        assert guard.preflight(item)['cpu_quota_us'] == 625
    else:
        with pytest.raises(ValueError, match='Redis CPU cgroup quota differs'):
            guard.preflight(item)
def test_redis_normalized_cap_translates_to_a_kernel_representable_quota():
    from chaosgen.lab.memory_pilot import kernel_memory_cap, validate_child_caps

    guard = module()
    limits = guard.dose_limits(.125, 256 * 2**20, 'low')
    quota, period = guard.cpu_bandwidth(limits)
    assert (quota, period) == (1250, 200000)
    assert quota * 100000 == limits['cpu_quota_us'] * period
    installed = {'cpu.max': '1250 200000', 'memory.swap.max': '0',
                 'memory.max': str(kernel_memory_cap(limits['memory_budget_bytes'], 4096))}
    validate_child_caps(limits, installed, 4096, cpu_bandwidth=(quota, period))
    with pytest.raises(ValueError, match='cap differs'):
        validate_child_caps(limits, {**installed, 'cpu.max': '1250 100000'}, 4096,
                            cpu_bandwidth=(quota, period))

