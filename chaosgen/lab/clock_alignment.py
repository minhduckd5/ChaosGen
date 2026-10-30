"""Pure node-exporter clock qualification; imports never contact the lab."""
import math

JOB = 'vm-node-exporters'
WORKERS = {'10.50.1.211:9100': 'k3s-worker1', '10.50.1.212:9100': 'k3s-worker2'}
METRICS = {'node_time': 'node_time_seconds', 'duration': 'scrape_duration_seconds',
           'ntp': 'node_timex_sync_status', 'up': 'up'}
STAMP_MARGIN_SECONDS = .005
CONTRACT = {
    'version': 'lab-source-clock/2', 'laptop_absolute_offset': 'recorded, not gated',
    'primary_method': 'native node_time_seconds paired with same-scrape scrape_duration_seconds',
    'worker_ntp_required': True, 'source_offset_upper_bound_seconds': 1,
    'worker_relative_upper_bound_seconds': 1, 'maximum_sample_age_seconds': 90,
    'maximum_request_elapsed_seconds': 2,
    'timestamp_margin_seconds': STAMP_MARGIN_SECONDS,
    'worker_bound': 'abs(node_time_seconds - timestamp(node_time_seconds)) + scrape_duration_seconds + timestamp margin',
    'relative_bound': 'abs(worker2 offset - worker1 offset) + both scrape durations + both timestamp margins',
    'ssh_clock_probes': False, 'unknown_blocks_admission': True,
    'assumptions': ['native current-time collector, not cached/replayed/explicit-timestamp data',
                    'configured job/instance labels identify the actual workers',
                    'clock rates stable between the two recent scrapes, no intervening clock step'],
    'unchanged': ['historical label schema and evidence', 'actual worker UTC and monotonic labels',
                  'monotonic expiry/watchdog', 'wall-versus-monotonic duration check <=1 s',
                  'health, traffic, dose and source-freshness thresholds'],
    'scope': 'current alignment qualification only; not authorization, label migration or live executor integration',
}


def query():
    selector = 'job="' + JOB + '",instance=~"10[.]50[.]1[.](211|212):9100"'
    branches = []
    for field, metric in METRICS.items():
        expression = metric + '{' + selector + '}'
        for role, value in ((field, expression), (field + '_stamp', 'timestamp(' + expression + ')')):
            branches.append('label_replace(' + value + ',"clock_field","' + role + '","",".*")')
    return ' or '.join(branches)


def qualify_transport(result, elapsed):
    result = {**result, 'reasons': list(result.get('reasons', []))}
    if type(elapsed) not in (int, float) or not math.isfinite(elapsed) or not 0 <= elapsed <= CONTRACT['maximum_request_elapsed_seconds']:
        result.update(passed=False, status='UNKNOWN')
        result['reasons'].append('Invalid clock request timing or elapsed time exceeds 2 s')
    else:
        result['elapsed_seconds'] = elapsed
    return result


def evaluate(body, *, laptop_offset_seconds=None):
    """One complete job result, no zero-fill, SSH fallback, training or I/O."""
    result = {'schema': 'lab-source-clock-result/2', 'contract_version': CONTRACT['version'],
              'passed': False, 'status': 'UNKNOWN', 'reasons': [], 'workers': {},
              'laptop_absolute_offset': 'information only', 'scope': CONTRACT['scope']}
    if laptop_offset_seconds is not None:
        if type(laptop_offset_seconds) not in (int, float) or not math.isfinite(laptop_offset_seconds):
            raise ValueError('Invalid optional laptop metadata')
        result['laptop_offset_seconds'] = laptop_offset_seconds
    try:
        if (body.get('status') != 'success' or body.get('warnings') or body.get('infos')
                or body.get('data', {}).get('resultType') != 'vector'):
            raise ValueError('Complete instant vector required')
        fields = set(METRICS) | {key + '_stamp' for key in METRICS}
        samples = {instance: {} for instance in WORKERS}
        evaluations = set()
        for row in body['data']['result']:
            labels = row['metric']
            if set(labels) - {'__name__', 'job', 'instance', 'fleet', 'clock_field'}:
                raise ValueError('Unexpected metric labels')
            instance, role = labels.get('instance'), labels.get('clock_field')
            if labels.get('job') != JOB or instance not in WORKERS or role not in fields:
                raise ValueError('Unexpected job, instance or clock role')
            if role in samples[instance]:
                raise ValueError('Ambiguous duplicate clock series')
            tick, raw = row['value']
            if type(tick) not in (int, float) or not isinstance(raw, str):
                raise ValueError('Malformed numeric sample')
            value = float(raw)
            if not math.isfinite(tick) or not math.isfinite(value):
                raise ValueError('Nonfinite clock sample')
            evaluations.add(tick)
            samples[instance][role] = value
        if len(evaluations) != 1:
            raise ValueError('One server evaluation timestamp required')
        evaluation = next(iter(evaluations))
        for instance, worker in WORKERS.items():
            sample = samples[instance]
            if set(sample) != fields:
                raise ValueError('Missing clock, duration, NTP, up or source timestamp')
            stamp = sample['node_time_stamp']
            if stamp <= 0 or sample['node_time'] <= 0:
                raise ValueError('Positive source timestamps required')
            if any(sample[field + '_stamp'] != stamp for field in METRICS):
                raise ValueError('Clock and duration are not from the same scrape')
            age = evaluation - stamp
            if not 0 <= age <= CONTRACT['maximum_sample_age_seconds']:
                raise ValueError('Stale or future-dated source sample')
            if sample['up'] != 1 or sample['ntp'] != 1:
                raise ValueError('Worker scrape or NTP synchronization not healthy')
            if not 0 < sample['duration'] <= 1:
                raise ValueError('Unknown, nonpositive or excessive scrape duration')
            offset = sample['node_time'] - stamp
            uncertainty = sample['duration'] + STAMP_MARGIN_SECONDS
            bound = abs(offset) + uncertainty
            result['workers'][worker] = {
                'instance': instance, 'job': JOB, 'sample_timestamp': stamp,
                'evaluation_timestamp': evaluation, 'age_seconds': age,
                'offset_seconds': offset, 'scrape_duration_seconds': sample['duration'],
                'uncertainty_seconds': uncertainty, 'absolute_offset_upper_bound_seconds': bound,
                'ntp_synchronized': True, 'same_scrape_verified': True,
                'passed': bound <= CONTRACT['source_offset_upper_bound_seconds']}
        first, second = (result['workers'][key] for key in ('k3s-worker1', 'k3s-worker2'))
        difference = second['offset_seconds'] - first['offset_seconds']
        uncertainty = first['uncertainty_seconds'] + second['uncertainty_seconds']
        bound = abs(difference) + uncertainty
        result['worker_relative'] = {'worker2_minus_worker1_seconds': difference,
                                    'uncertainty_seconds': uncertainty,
                                    'absolute_offset_upper_bound_seconds': bound,
                                    'scrape_timestamp_separation_seconds': abs(second['sample_timestamp'] - first['sample_timestamp']),
                                    'passed': bound <= CONTRACT['worker_relative_upper_bound_seconds']}
        result['passed'] = all(row['passed'] for row in result['workers'].values()) and result['worker_relative']['passed']
        result['status'] = 'PASS' if result['passed'] else 'REJECTED'
        if not result['passed']:
            result['reasons'].append('Clock offset plus scrape uncertainty exceeds 1 s')
    except (ValueError, KeyError, TypeError, OverflowError) as exc:
        result['reasons'].append(str(exc) if isinstance(exc, ValueError) else 'Malformed clock response')
    return result
