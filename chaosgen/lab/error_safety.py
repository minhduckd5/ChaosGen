"""Prospective counter-based safety; historical controller bytes stay unchanged."""
import hashlib
import json
import math
import subprocess
import time

VERSION = 'lab-counter-error-safety/3'
MAX_WINDOW_JITTER_SECONDS = 1.0
SELECTOR = 'job="otel-collector",instance="otel-collector:8889",service_namespace="default",service_name="frontend"'
COUNT = 'http_server_request_duration_seconds_count{'+SELECTOR+'}'
QUERY = ('label_replace('+COUNT+',"sample_kind","count","",".*") or '
         'label_replace(timestamp('+COUNT+'),"sample_kind","clock","",".*")')
LABELS = set('__name__ cluster deployment_environment environment exported_job http_request_method http_response_status_code instance job network_protocol_name network_protocol_version server_address server_port service_name service_namespace telemetry_sdk_language telemetry_sdk_name telemetry_sdk_version url_scheme sample_kind'.split())


class CounterIntervalError(ValueError):
    """Incomplete observed support; never infer missing counter values."""
    def __init__(self, support):
        super().__init__('Incomplete raw frontend interval')
        self.support = support


def target_metadata(identity, node):
    if (identity['service'] not in {'recommendationservice', 'paymentservice', 'productcatalogservice', 'shippingservice'}
            or identity.get('namespace', 'default') != 'default' or node not in {'k3s-worker1', 'k3s-worker2'}):
        raise ValueError('Target metadata scope differs')
    projection = '{range .items[*]}{.metadata.uid}{"|"}{.spec.nodeName}{"|"}{.status.containerStatuses[0].containerID}{"|"}{.status.containerStatuses[0].ready}{"|"}{.status.containerStatuses[0].restartCount}{"|"}{.status.containerStatuses[0].state.terminated.reason}{"\\n"}{end}'
    began = time.monotonic()
    result = subprocess.run(['kubectl', '--context', 'default', '--namespace', 'default', '--request-timeout=1s',
        'get', 'pods', '-l', 'app='+identity['service'], '-o', 'jsonpath='+projection], capture_output=True, timeout=5)
    elapsed = time.monotonic()-began
    if result.returncode or len(result.stdout) > 4096:
        raise ValueError('Target metadata unavailable under the one-second API request deadline')
    rows = result.stdout.decode().strip().splitlines()
    if len(rows) != 1: raise ValueError('Exactly one target metadata row required')
    uid, actual_node, cid, ready, restarts, reason = rows[0].split('|')
    if (actual_node != node or not cid.startswith('containerd://') or ready not in {'true', 'false'}
            or not restarts.isdigit()):
        raise ValueError('Target metadata node/runtime differs')
    return {'uid': uid, 'container_id': cid.removeprefix('containerd://'), 'ready': ready == 'true',
            'restarts': int(restarts), 'oom': reason == 'OOMKilled'}, elapsed


def decode(body):
    if (body.get('status') != 'success' or body.get('warnings') or body.get('infos')
            or body['data']['resultType'] != 'matrix' or not body['data']['result']):
        raise ValueError('Raw frontend counters unavailable')
    groups = {}
    for row in body['data']['result']:
        labels = row['metric']
        if (set(labels)-LABELS or labels.get('sample_kind') not in {'count', 'clock'}
                or labels.get('job') != 'otel-collector' or labels.get('instance') != 'otel-collector:8889'
                or labels.get('service_namespace') != 'default' or labels.get('service_name') != 'frontend'
                or not labels.get('http_response_status_code', '').isdigit()
                or not 100 <= int(labels['http_response_status_code']) <= 599):
            raise ValueError('Raw frontend series escaped pinned scope')
        key = json.dumps({k: v for k, v in labels.items() if k not in {'__name__', 'sample_kind'}}, sort_keys=True)
        group = groups.setdefault(key, {'status': labels['http_response_status_code']})
        kind = labels['sample_kind']
        if kind in group:
            raise ValueError('Duplicate raw frontend series')
        points = {}
        for tick, value in row['values']:
            value = float(value)
            if (tick in points or not math.isfinite(tick) or not math.isfinite(value) or value < 0
                    or kind == 'count' and (value > 2**53 or not value.is_integer())):
                raise ValueError('Invalid raw frontend counter sample')
            points[tick] = value
        group[kind] = points
    result = []
    for key, group in groups.items():
        if set(group) != {'status', 'count', 'clock'} or set(group['count']) != set(group['clock']):
            raise ValueError('Counter and source-clock support differ')
        samples = {}
        previous = None
        for tick in sorted(group['count']):
            clock, count = group['clock'][tick], group['count'][tick]
            if clock > tick or previous is not None and clock < previous:
                raise ValueError('Source clock stepped or escaped evaluation')
            if clock in samples and samples[clock] != count:
                raise ValueError('Counter changed without a new source sample')
            samples[clock] = int(count); previous = clock
        result.append({'series_sha256': hashlib.sha256(key.encode()).hexdigest(),
                       'status': group['status'], 'samples': sorted(samples.items())})
    return result


def counts(series, tick):
    output = {'policy': VERSION, 'evaluation_epoch': tick, 'series': len(series)}
    for name, duration in [('slow', 300), ('fast', 120)]:
        rows = []
        for item in series:
            points = [(stamp, value) for stamp, value in item['samples'] if stamp <= tick]
            if not points or not 0 <= tick-points[-1][0] <= 60:
                raise ValueError('Stale raw frontend counter')
            end, latest = points[-1]
            before = [(stamp, value) for stamp, value in points if stamp <= end-duration]
            if not before or end-before[-1][0] > duration+30+MAX_WINDOW_JITTER_SECONDS:
                raise CounterIntervalError({
                    'window': name, 'required_seconds': duration,
                    'series_sha256': item['series_sha256'], 'status': item['status'],
                    'evaluation_epoch': tick, 'sample_count': len(points),
                    'oldest_source_epoch': points[0][0], 'latest_source_epoch': end,
                    'latest_age_seconds': tick-end,
                    'nearest_start_source_epoch': before[-1][0] if before else None,
                    'nearest_span_seconds': end-before[-1][0] if before else None,
                    'max_source_gap_seconds': max((b[0]-a[0] for a, b in zip(points, points[1:])), default=0),
                    'condition': 'nearest_start_too_old' if before else 'no_start_sample',
                })
            start, first = before[-1]
            support = [(stamp, value) for stamp, value in points if stamp >= start]
            if any(b[0]-a[0] > 60 or b[1] < a[1] for a, b in zip(support, support[1:])):
                raise ValueError('Frontend reset or scrape gap')
            rows.append({'series_sha256': item['series_sha256'], 'status': item['status'],
                         'start_source_epoch': start, 'end_source_epoch': end,
                         'start_counter': first, 'end_counter': latest, 'delta': latest-first})
        if not rows or len({(r['start_source_epoch'], r['end_source_epoch']) for r in rows}) != 1:
            raise ValueError('Frontend status series do not share sample endpoints')
        total = sum(r['delta'] for r in rows)
        failed = sum(r['delta'] for r in rows if r['status'].startswith('5'))
        output[name] = {'total': total, 'failed': failed,
                        'span_seconds': rows[0]['end_source_epoch']-rows[0]['start_source_epoch'], 'sources': rows}
    return output


def require_safe(value):
    if value['policy'] != VERSION:
        raise ValueError('Counter safety policy differs')
    for name, duration in [('slow', 300), ('fast', 120)]:
        row = value[name]
        if (any(type(row[k]) is not int for k in ('total', 'failed'))
                or not 0 <= row['failed'] <= row['total'] or row['total'] <= 0
                or not duration <= row['span_seconds'] <= duration+30+MAX_WINDOW_JITTER_SECONDS):
            raise ValueError('Counter safety support invalid')
    slow, fast = value['slow'], value['fast']
    if slow['total'] < 500:
        raise ValueError('Fewer than 500 completed requests; safety UNKNOWN')
    if slow['failed']*100 >= slow['total'] or (fast['failed'] >= 3 and fast['failed']*100 >= 2*fast['total']):
        raise ValueError('Prospective frontend error safety threshold failed')
    return True


def fetch(control, start, end):
    body = control.get_json('/api/v1/query_range', {'query': QUERY,
        'start': int(start//15)*15, 'end': int(end//15)*15, 'step': 15, 'timeout': '1s'})
    return decode(body), body


def install(control, first):
    """Bind explicitly to one fresh executor; imports and installation do not connect."""
    original_healthy = control.healthy

    def snapshot(identity, node, intervals):
        tick = time.time()
        body = control.get_json('/api/v1/query', {'query': control.health_query(intervals), 'time': tick, 'timeout': '1s'})
        if (body.get('status') != 'success' or body.get('warnings') or body.get('infos')
                or body['data']['resultType'] != 'vector'):
            raise ValueError('Incomplete numeric safety response')
        signals = {}
        for row in body['data']['result']:
            name = row['metric'].get('signal')
            if set(row['metric']) != {'signal'} or name in signals or abs(float(row['value'][0])-tick) > 1:
                raise ValueError('Ambiguous or mismatched safety response')
            signals[name] = float(row['value'][1])
        target, elapsed = target_metadata(identity, node)
        value = {'signals': signals, 'target': target, 'collected_at': tick, 'scrape_intervals': intervals,
                 'metadata_transport': {'process_budget_seconds': 5, 'api_request_timeout_seconds': 1,
                                        'elapsed_seconds': elapsed}}
        series, _ = fetch(control, tick-390, tick)
        value['error_counts'] = counts(series, tick)
        return value

    def healthy(value, now, identity, baseline):
        if (value['error_counts']['evaluation_epoch'] != value['collected_at']
                or not math.isfinite(value['signals']['errors']) or not 0 <= value['signals']['errors'] <= 1):
            raise ValueError('Error observation/source evaluation differs')
        require_safe(value['error_counts'])
        projected = {**value, 'signals': {**value['signals'], 'errors': 0.0}}
        # Replace only the historical ratio gate; preserve its measured value in evidence.
        return original_healthy(projected, now, identity, baseline)

    def calm_history(identity, node, intervals):
        latest = snapshot(identity, node, intervals)
        healthy(latest, time.time(), identity, latest['target'])
        end = latest['collected_at']; start = end-1800
        body = control.get_json('/api/v1/query_range', {'query': control.health_query(intervals),
            'start': start, 'end': end, 'step': 60, 'timeout': '1s'})
        if (body.get('status') != 'success' or body.get('warnings') or body.get('infos')
                or body['data']['resultType'] != 'matrix'):
            raise ValueError('Thirty-minute health history unavailable')
        signals = {}
        for row in body['data']['result']:
            if set(row['metric']) != {'signal'} or row['metric']['signal'] in signals or len(row['values']) != 31:
                raise ValueError('Incomplete/ambiguous health history')
            signals[row['metric']['signal']] = row['values']
        series, raw = fetch(control, start-390, end)
        observations = []
        for index in range(31):
            tick = start+60*index; values = {}
            for key, points in signals.items():
                at, value = points[index]
                if abs(at-tick) > 1:
                    raise ValueError('Health history grid differs')
                values[key] = float(value)
            error = counts(series, tick)
            healthy({'signals': values, 'error_counts': error, 'collected_at': tick,
                     'scrape_intervals': intervals, 'target': latest['target']}, tick, identity, latest['target'])
            observations.append(error)
        selector = 'namespace="default",job="kube-state-metrics",instance="'+control.SOURCES['kube-state-metrics']+'",pod=~"('+'|'.join(control.HEALTH_SERVICES)+')-.+"'
        counter = 'kube_pod_container_status_restarts_total{'+selector+'}'
        expressions = {'restarts': 'sum(increase('+counter+'[30m]))',
                       'series': 'count(count_over_time('+counter+'[30m]))',
                       'support': 'min(count_over_time('+counter+'[30m]))'}
        query = ' or '.join('label_replace(('+expr+'),"signal","'+key+'","",".*")' for key, expr in expressions.items())
        raw_restart = control.get_json('/api/v1/query', {'query': query, 'time': end, 'timeout': '1s'})
        if (raw_restart.get('status') != 'success' or raw_restart.get('warnings') or raw_restart.get('infos')
                or raw_restart['data']['resultType'] != 'vector'):
            raise ValueError('Restart history unavailable')
        checks = {}
        for row in raw_restart['data']['result']:
            if set(row['metric']) != {'signal'} or row['metric']['signal'] in checks:
                raise ValueError('Restart history ambiguous')
            checks[row['metric']['signal']] = float(row['value'][1])
        if (set(checks) != {'restarts', 'series', 'support'} or checks['restarts'] != 0 or checks['series'] != 12
                or checks['support'] < math.floor(1800/intervals['kube-state-metrics'])-1):
            raise ValueError('Restart/rollout/gap in calm support')
        return {'start': start, 'end': end, 'validated_minute_snapshots': 31,
                'restart_checks': checks, 'latest': latest, 'error_observations': observations,
                'error_counter_raw_support': raw, 'error_policy': VERSION}

    control.snapshot, control.healthy, first.calm_history = snapshot, healthy, calm_history
