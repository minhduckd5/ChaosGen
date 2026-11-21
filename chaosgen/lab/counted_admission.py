"""Pure counted-session admission/staging design; never connects or stages files."""
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import math
from pathlib import PurePosixPath

from chaosgen.lab.approved_bridge import REHEARSED, ROOT, pin

SERVICES = ('recommendationservice', 'paymentservice', 'productcatalogservice', 'shippingservice')


def load_rehearsed(name):
    source = 'scripts/' + name + '.py'
    if source not in REHEARSED:
        raise ValueError('Only named rehearsed modules may be loaded')
    path = ROOT / source
    if any(pin(ROOT / source) != expected for source, expected in REHEARSED.items()):
        raise ValueError('Rehearsed source changed')
    spec = importlib.util.spec_from_file_location('counted_' + name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if name == 'lab_resource_guard':
        # Offline structural checks retain Linux path semantics on Windows; no host I/O.
        module.Path, module.CGROUP = PurePosixPath, PurePosixPath('/sys/fs/cgroup')
    return module


def identity_hash(identity):
    return hashlib.sha256(json.dumps(identity, sort_keys=True, allow_nan=False).encode()).hexdigest()


def validate_cells(session, cells):
    amended = session == 'gate-c-amended7'
    indices = (0, 1, 2, 3, 4, 6, 7) if amended else tuple(range(8))
    if session not in {'gate-c', 'gate-d', 'gate-c-amended7'} or len(cells) != len(indices):
        raise ValueError('Exact original eight-cell or prospectively amended seven-cell design required')
    guard = load_rehearsed('lab_resource_guard')
    episodes, bindings = set(), {}
    for index, cell in zip(indices, cells):
        prefix = 'gate-c' if amended else session
        if set(cell) != {'slot', 'worker', 'identity'} or cell['slot'] != f'{prefix}-attempt-{index+1:02d}':
            raise ValueError('Closed, ordered cell schema required')
        identity = cell['identity']
        if set(identity) != guard.REQUIRED - {'app_pid', 'app_start_ticks'} | guard.OPTIONAL:
            raise ValueError('Closed identity with explicit namespace/dose required')
        # Same structural validation used before resolve_identity touches the host.
        guard.validate_request({**identity, 'app_pid': 2, 'app_start_ticks': 1})
        expected = '/sys/fs/cgroup/kubepods.slice/kubepods-burstable.slice/kubepods-burstable-pod'
        if identity['target_cgroup'] != expected + identity['pod_uid'].replace('-', '_') + '.slice':
            raise ValueError('Exact recorded k3s Pod cgroup required')
        service, kind = SERVICES[index // 2], ('cpu', 'memory')[index % 2]
        full = service in SERVICES[:2]
        if session == 'gate-d':
            full = not full
        if (identity['service'] != service or identity['kind'] != kind
                or identity['duration_seconds'] != 120 or identity['dose'] != ('full' if full else 'low')
                or cell['worker'] != ('k3s-worker1' if service in SERVICES[:2] else 'k3s-worker2')
                or identity['episode'] in episodes):
            raise ValueError('Recipe cell, worker, duration, dose or episode differs')
        binding = {k: v for k, v in identity.items() if k not in {'episode', 'kind'}}
        if service in bindings and bindings[service] != binding:
            raise ValueError('One unchanged binding per service required')
        bindings[service] = binding
        episodes.add(identity['episode'])
    if len({binding['pod_uid'] for binding in bindings.values()}) != 4:
        raise ValueError('Distinct service Pod identities required')
    return cells


def fit_cell(guard, identity, fit_admission):
    if fit_admission['helper_source_sha256'] != REHEARSED['scripts/lab_resource_guard.py']:
        raise ValueError('Pinned helper required')
    admission = fit_admission['services'][identity['service']]
    if admission['capacity'] != {k: identity[k] for k in ('cpu_limit_cores', 'memory_limit_bytes')}:
        raise ValueError('Fit-admission capacity differs')
    profile = admission['profiles'][identity['dose']]
    limits = guard.dose_limits(identity['cpu_limit_cores'], identity['memory_limit_bytes'], identity['dose'])
    if profile['limits'] != limits:
        raise ValueError('Dose mapping differs; never lower or substitute')
    fit = profile['cells'][identity['kind']]
    expected_dose = limits['cpu_quota_us'] / 100000 if identity['kind'] == 'cpu' else limits['payload_bytes']
    if fit['bounded_dose'] != expected_dose:
        raise ValueError('Fit dose amount differs from unchanged helper profile')
    admitted = (expected_dose > 0 and fit['status'] == 'ADMITTED_FIT_RULE_ONLY'
                and fit['headroom_passed'] is True and not fit['reasons'])
    return limits, admitted


def staging_design(session, cells, fit_admission, inventory):
    """Match saved inputs; runtime admission remains UNKNOWN until live qualification."""
    validate_cells(session, cells)
    guard = load_rehearsed('lab_resource_guard')
    if (fit_admission['helper_source_sha256'] != REHEARSED['scripts/lab_resource_guard.py']
            or len(inventory) != 4 or {row['service'] for row in inventory} != set(SERVICES)):
        raise ValueError('Pinned helper and exact unambiguous inventory required')
    rows = []
    for cell in cells:
        identity = cell['identity']
        target = next(row for row in inventory if row['service'] == identity['service'])
        if (target['worker'] != cell['worker'] or any(target[k] != identity[k] for k in
                ('namespace', 'pod_uid', 'container_id', 'target_cgroup', 'cpu_limit_cores', 'memory_limit_bytes'))):
            raise ValueError('Saved target binding or capacity drift')
        limits, admitted = fit_cell(guard, identity, fit_admission)
        rows.append({'slot': cell['slot'], 'identity_sha256': identity_hash(identity),
            'saved_fit_status': 'ADMITTED_FIT_RULE_ONLY' if admitted else 'UNAVAILABLE',
            'runtime_status': 'UNKNOWN', 'limits': limits,
            'identity_file': '/var/lib/chaosgen-lab-resource/identities/' + identity['episode'] + '.json',
            'write_policy': 'Owner-only, root-owned 0600, exclusive new canonical episode, never overwrite',
            'identity': identity})
    return {'schema': 'counted-staging-design/1', 'live_ready': False, 'network_accessed': False,
            'rows': rows, 'runtime_requirements': [
                'Current source/helper pins, root ownership and exact target PID/start/cgroup/capacity',
                'Both workers NTP and frozen counted-study clock contract or separately reviewed revision; no automatic r8 inheritance',
                'Idle global lock and all workers clear, no staged/reused episode',
                'Current >=420s clean support and unchanged frontend/traffic/identity/restart/OOM guards',
                'Resolve through unchanged helper.resolve_identity; positive memory payload and current 80% headroom',
                'Separately approved host staging followed by unchanged controller.execute; controller owns lock/cleanup']}


def validate_label(identity, label):
    if (label['schema'] not in {'lab-actual-fault-label/1', 'lab-actual-fault-label/2'}
            or label['schema'] == 'lab-actual-fault-label/2' and label.get('clock_contract') != 'lab-source-clock/2'
            or label['counted'] is not True
            or any(label[k] != identity[k] for k in ('episode', 'service', 'pod_uid', 'kind', 'dose'))):
        raise ValueError('Actual label does not match counted identity')
    start, end = [datetime.fromisoformat(label[k]) for k in ('onset_utc', 'removed_utc')]
    if any(value.utcoffset() != timezone.utc.utcoffset(value) for value in (start, end)):
        raise ValueError('UTC actual labels required')
    ticks = [label[k] for k in ('onset_monotonic', 'removed_monotonic')]
    if any(type(value) not in (int, float) or not math.isfinite(value) for value in ticks):
        raise ValueError('Finite worker monotonic labels required')
    elapsed = ticks[1] - ticks[0]
    if not 119 <= elapsed <= 125 or abs((end - start).total_seconds() - elapsed) > 1:
        raise ValueError('Duration/worker clock inconsistent with normal counted expiry')
    return label


def counted_label(identity, status):
    guard = load_rehearsed('lab_resource_guard')
    request = guard.validate_request(status['state']['request'])
    if ({k: v for k, v in request.items() if k not in {'app_pid', 'app_start_ticks'}} != identity
            or status['stopped']['episode'] != identity['episode']
            or status['stopped']['owned_workers_remaining'] is not False
            or status['stopped']['reason'] not in {'duration_expired', 'owned_worker_exited'}):
        raise ValueError('Worker receipt or identity unqualified')
    label = load_rehearsed('run_lab_first_light').labels(identity, status)
    label.update(kind=identity['kind'], dose=identity['dose'], counted=True)
    return validate_label(identity, label)
