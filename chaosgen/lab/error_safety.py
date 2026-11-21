"""Prospective counter-based safety; historical controller bytes stay unchanged."""
import hashlib
import json
import math
import subprocess
import time

VERSION = 'lab-counter-error-safety/6'
MAX_WINDOW_JITTER_SECONDS = 1.0
SELECTOR = 'job="otel-collector",instance="otel-collector:8889",service_namespace="default",service_name="frontend"'
COUNT = 'http_server_request_duration_seconds_count{'+SELECTOR+'}'
QUERY = ('label_replace('+COUNT+',"sample_kind","count","",".*") or '
         'label_replace(timestamp('+COUNT+'),"sample_kind","clock","",".*")')
REMAINING_CHAIN_COUNT = 'chaosgen_frontend_http_responses_total'
REMAINING_CHAIN_QUERY = QUERY.replace('http_server_request_duration_seconds_count', REMAINING_CHAIN_COUNT)
PLACED_TARGET_WORKERS = {'adservice': 'k3s-worker1', 'checkoutservice': 'k3s-worker2',
                         'currencyservice': 'k3s-worker2', 'frontend': 'k3s-worker2',
                         'loadgenerator': 'k3s-worker1'}
LABELS = set('__name__ cluster deployment_environment environment exported_job http_request_method http_response_status_code instance job network_protocol_name network_protocol_version server_address server_port service_name service_namespace telemetry_sdk_language telemetry_sdk_name telemetry_sdk_version url_scheme sample_kind'.split())


class CounterIntervalError(ValueError):
    """Incomplete observed support; never infer missing counter values."""
    def __init__(self, support):
        super().__init__('Incomplete raw frontend interval')
        self.support = support


def target_metadata(identity, node, *, api_timeout=1, process_timeout=5, classify_transient=False):
    service = identity['service']
    if (service not in {'recommendationservice', 'paymentservice', 'productcatalogservice', 'shippingservice', 'emailservice', 'cartservice', 'redis-cart'} | PLACED_TARGET_WORKERS.keys()
            or identity.get('namespace', 'default') != 'default' or node not in {'k3s-worker1', 'k3s-worker2'}
            or service in {'emailservice', 'cartservice', 'redis-cart'} and node != 'k3s-worker2'
            or service in PLACED_TARGET_WORKERS and node != PLACED_TARGET_WORKERS[service]):
        raise ValueError('Target metadata scope differs')
    projection = '{range .items[*]}{.metadata.uid}{"|"}{.spec.nodeName}{"|"}{.status.containerStatuses[0].containerID}{"|"}{.status.containerStatuses[0].ready}{"|"}{.status.containerStatuses[0].restartCount}{"|"}{.status.containerStatuses[0].state.terminated.reason}{"\\n"}{end}'
    began = time.monotonic()
    try:
        result = subprocess.run(['kubectl', '--context', 'default', '--namespace', 'default', f'--request-timeout={api_timeout}s',
            'get', 'pods', '-l', 'app='+identity['service'], '-o', 'jsonpath='+projection], capture_output=True, timeout=process_timeout)
    except subprocess.TimeoutExpired as exc:
        if classify_transient:
            from chaosgen.lab.recovery_observer import TransientReadError
            raise TransientReadError('metadata_process_timeout') from exc
        raise
    elapsed = time.monotonic()-began
    if len(result.stdout) > 4096:
        raise ValueError('Target metadata output exceeds budget')
    if result.returncode:
        stderr = result.stderr.lower()
        if any(x in stderr for x in (b'forbidden', b'unauthorized', b'permission denied')):
            category, reason = 'access_denied', 'Target metadata access denied'
        elif any(x in stderr for x in (b'context deadline exceeded', b'i/o timeout')):
            if classify_transient:
                from chaosgen.lab.recovery_observer import TransientReadError
                raise TransientReadError('metadata_request_timeout')
            category, reason = 'request_timeout', 'Target metadata request timed out'
        else:
            category, reason = 'unclassified', 'Target metadata nonzero exit (unclassified)'
        error = ValueError(reason)
        error.metadata_failure = {
            'category': category, 'returncode': result.returncode, 'elapsed_seconds': round(elapsed, 3),
        }
        raise error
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
    query = REMAINING_CHAIN_QUERY if getattr(control, '_remaining_chain_counters', False) else QUERY
    body = control.get_json('/api/v1/query_range', {'query': query,
        'start': int(start//15)*15, 'end': int(end//15)*15, 'step': 15, 'timeout': '1s'})
    if (getattr(control, '_post_removal_observation', False) and body.get('status') == 'success'
            and not body.get('warnings') and not body.get('infos')
            and body.get('data', {}).get('resultType') == 'matrix'
            and body['data'].get('result') == []):
        from chaosgen.lab.recovery_observer import TransientReadError
        raise TransientReadError('counter_series_missing', {'missing_series_count': len(control._frontend_series_inventory),
            'missing_series_sha256': sorted(control._frontend_series_inventory)[:16], 'five_xx_series_observed': False})
    return decode(body), body


def check_recovery_signals(signals, tick, intervals, now):
    """Fail on measured unsafe signals before another read can fail transiently."""
    required = {'p95', 'errors', 'traffic', 'count_clock', 'bucket_clock', 'kube_clock',
                'ready', 'ready_count', 'count_support', 'bucket_support'}
    if set(signals)-required or any(not math.isfinite(v) for v in signals.values()):
        raise ValueError('Missing/nonfinite health support')
    if (('p95' in signals and not 0 <= signals['p95'] < 1) or
            ('traffic' in signals and signals['traffic'] <= 0) or
            ('ready' in signals and signals['ready'] != 1) or
            ('ready_count' in signals and signals['ready_count'] != 12)):
        raise ValueError('Frontend/traffic/readiness safety threshold failed')
    if set(signals) != required:
        from chaosgen.lab.recovery_observer import TransientReadError
        raise TransientReadError('health_sample_missing')
    if not 0 <= now-tick <= 10: raise ValueError('Health snapshot expired')
    if not 0 <= signals['errors'] <= 1: raise ValueError('Error observation/source evaluation differs')
    if signals['count_support'] < 2 or signals['bucket_support'] < 2:
        raise ValueError('Insufficient per-series rate support')
    for signal, job in [('count_clock', 'otel-collector'), ('bucket_clock', 'otel-collector'),
                        ('kube_clock', 'kube-state-metrics')]:
        if not 0 <= now-signals[signal] <= 2*intervals[job]: raise ValueError('Stale source clock')
    if not (0 <= signals['p95'] < 1 and signals['traffic'] > 0 and signals['ready'] == 1 and signals['ready_count'] == 12):
        raise ValueError('Frontend/traffic/readiness safety threshold failed')


def retry_metadata_timeout(identity, node):
    began = time.monotonic()
    try:
        target, elapsed = target_metadata(identity, node)
    except ValueError as exc:
        remaining = 5 - (time.monotonic() - began)
        if getattr(exc, 'metadata_failure', {}).get('category') != 'request_timeout' or remaining < 1:
            raise
        target, _ = target_metadata(identity, node, process_timeout=remaining)
        return target, time.monotonic() - began, 2
    return target, elapsed, 1


def install(control, first, *, retry_armed_metadata=False):
    """Bind explicitly to one fresh executor; imports and installation do not connect."""
    original_healthy = control.healthy
    control._frontend_series_inventory = {}

    def health_query(identity, intervals):
        if identity['service'] == 'frontend':
            return control.health_query(intervals, check_frontend_probes=True)
        return control.health_query(intervals)

    def snapshot(identity, node, intervals, *, disarmed_metadata=False):
        metadata_attempts = 1
        tick = time.time()
        body = control.get_json('/api/v1/query', {'query': health_query(identity, intervals), 'time': tick, 'timeout': '1s'})
        if (body.get('status') != 'success' or body.get('warnings') or body.get('infos')
                or body['data']['resultType'] != 'vector'):
            raise ValueError('Incomplete numeric safety response')
        signals = {}
        for row in body['data']['result']:
            name = row['metric'].get('signal')
            if set(row['metric']) != {'signal'} or name in signals or abs(float(row['value'][0])-tick) > 1:
                raise ValueError('Ambiguous or mismatched safety response')
            signals[name] = float(row['value'][1])
        if getattr(control, '_post_removal_observation', False):
            recovery_signals = signals
            if identity['service'] == 'frontend':
                control.verify_frontend_probes(signals, time.time())
                recovery_signals = {key: value for key, value in signals.items() if key not in control.FRONTEND_PROBE_SIGNALS}
            check_recovery_signals(recovery_signals, tick, intervals, time.time())
        if getattr(control, '_post_removal_observation', False):
            began = time.monotonic()
            try:
                target, elapsed = target_metadata(identity, node, api_timeout=5, process_timeout=8, classify_transient=True)
            except Exception as exc:
                control._recovery_event('metadata', 'transient' if type(exc).__name__ == 'TransientReadError' else 'failed', time.monotonic()-began)
                raise
            control._recovery_event('metadata', 'ok', elapsed)
        else:
            try:
                if disarmed_metadata:
                    target, elapsed = target_metadata(identity, node, api_timeout=5, process_timeout=8)
                elif retry_armed_metadata:
                    target, elapsed, metadata_attempts = retry_metadata_timeout(identity, node)
                else:
                    target, elapsed = target_metadata(identity, node)
            except ValueError as exc:
                failure = getattr(exc, 'metadata_failure', None)
                if failure is None:
                    raise
                # Keep the pinned controller's receipt format and never forward kubectl stderr.
                receipt_error = ValueError(
                    f'{exc} [category={failure["category"]}, exit={failure["returncode"]}, '
                    f'elapsed={failure["elapsed_seconds"]:.3f}s]'
                )
                receipt_error.metadata_failure = failure
                raise receipt_error from None
        extended_metadata = disarmed_metadata or getattr(control, '_post_removal_observation', False)
        value = {'signals': signals, 'target': target, 'collected_at': tick, 'scrape_intervals': intervals,
                 'metadata_transport': {'process_budget_seconds': 8 if extended_metadata else 5, 'api_request_timeout_seconds': 5 if extended_metadata else 1,
                                        'elapsed_seconds': elapsed}}
        if retry_armed_metadata and not extended_metadata:
            value['metadata_transport']['attempts'] = metadata_attempts
        if getattr(control, '_post_removal_observation', False):
            # Never hide a measured readiness, identity, restart or latency breach behind a missing counter.
            baseline = control._recovery_baselines.get(identity['service'], target)
            projected = {**value, 'signals': {**signals, 'errors': 0.0}}
            original_healthy(projected, time.time(), identity, baseline)
        series, _ = fetch(control, tick-390, tick)
        value['error_counts'] = counts(series, tick)
        if getattr(control, '_post_removal_observation', False):
            current = {row['series_sha256']: row['status'] for row in series}
            # A partial inventory is never projected to zero failures.
            require_safe(value['error_counts'])
            missing = sorted(set(control._frontend_series_inventory)-set(current))
            if missing or not any(status.startswith('5') for status in current.values()):
                from chaosgen.lab.recovery_observer import TransientReadError
                raise TransientReadError('counter_series_missing', {'missing_series_sha256': missing[:16],
                    'missing_series_count': len(missing),
                    'five_xx_series_observed': any(status.startswith('5') for status in current.values())})
            control._frontend_series_inventory.update(current)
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
        body = control.get_json('/api/v1/query_range', {'query': health_query(identity, intervals),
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
