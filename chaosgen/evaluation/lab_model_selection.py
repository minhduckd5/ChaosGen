"""Offline validation-only ranking; never fits, loads or promotes a model."""
import math

CANDIDATES = ('isolation_forest', 'per_service_median_iqr', 'pooled_median_iqr')
CURRENT = 'isolation_forest'


def select_frozen_candidate(evidence, protocol):
    """Validation-only sensitivity/incident review; never changes runtime selection."""
    if protocol.get('version') != 'lab-frozen-selection/2':
        raise ValueError('Explicit frozen selection protocol required')
    if evidence.get('split') != 'validation' or evidence.get('final_data_used') is not False:
        raise ValueError('Gate D/final data must never select a model')
    current = protocol['current_reference']
    if current not in CANDIDATES:
        raise ValueError('Unsupported current reference')
    keep = {'selected': current, 'action': 'KEEP_CURRENT', 'promotion_authorized': False,
            'runtime_selection_changed': False, 'reference_is_deployed': False}
    ids = evidence['episode_ids']; final = evidence['final_episode_ids']
    if (len(ids) != len(set(ids)) or len(final) != len(set(final))
            or any(not isinstance(x, str) or not x for x in ids+final) or set(ids)&set(final)):
        raise ValueError('Distinct disjoint validation/final episode IDs required')
    records = evidence['records']
    if len(records) != 3 or {r['candidate'] for r in records} != set(CANDIDATES):
        return {**keep, 'reason': 'INSUFFICIENT_CANDIDATES'}
    if (len({r['healthy_cohort_sha256'] for r in records}) != 1
            or len({r['coincidence_plan_sha256'] for r in records}) != 1):
        raise ValueError('Candidate healthy cohorts or coincidence plans differ')
    for row in records:
        if (row.get('split') != 'validation' or set(row['episode_ids']) != set(ids)
                or len(row['episode_ids']) != len(ids)):
            raise ValueError('Candidate cohorts or split differ')
        for key in ['right_service_hits_5min', 'healthy_incidents', 'coincidence_any_hits',
                    'coincidence_assigned_hits', 'coincidence_windows']:
            if type(row[key]) is not int or row[key] < 0:
                raise ValueError('Nonnegative integer metric counts required')
        if (row['right_service_hits_5min'] > len(ids) or row['coincidence_windows'] <= 0
                or max(row['coincidence_any_hits'],row['coincidence_assigned_hits']) > row['coincidence_windows']
                or row['coincidence_assigned_hits'] > row['coincidence_any_hits']):
            raise ValueError('Metric counts exceed support')
        for key in ['coverage', 'healthy_hours']:
            value = row[key]
            if type(value) not in (int,float) or not math.isfinite(value) or value < 0:
                raise ValueError('Finite nonnegative evidence support required')
        delay = row['median_delay_seconds']
        if (row['coverage'] > 1 or row['healthy_hours'] <= 0 or
                delay is not None and (type(delay) not in (int,float) or not math.isfinite(delay) or delay < 0)):
            raise ValueError('Invalid coverage, exposure or delay')
    cpu, memory = evidence['cpu_episodes'], evidence['memory_episodes']
    if any(type(x) is not int or x < 0 for x in [cpu,memory]) or cpu+memory != len(ids):
        raise ValueError('CPU/memory counts must partition validation')
    minimum = protocol['minimum_evidence']
    if (len(ids) < minimum['episodes'] or cpu < minimum['cpu_episodes']
            or memory < minimum['memory_episodes']
            or any(r['coverage'] < minimum['coverage'] or r['healthy_hours'] < minimum['healthy_hours'] for r in records)):
        return {**keep, 'reason': 'INSUFFICIENT_VALIDATION_EVIDENCE',
                'observed_episodes': len(ids), 'cpu_episodes': cpu, 'memory_episodes': memory}
    def metrics(row):
        return (row['right_service_hits_5min']/len(ids),row['healthy_incidents']/row['healthy_hours'],
                row['coincidence_assigned_hits']/row['coincidence_windows'],
                row['coincidence_any_hits']/row['coincidence_windows'])
    baseline = next(r for r in records if r['candidate'] == current)
    bm = metrics(baseline)
    eligible = [r for r in records if metrics(r)[0]-bm[0] >= protocol['minimum_recall_gain']
                and all(a <= b for a,b in zip(metrics(r)[1:],bm[1:]))]
    if not eligible:
        return {**keep, 'reason': 'NO_SENSITIVITY_GAIN_WITHOUT_FALSE_ALARM_REGRESSION'}
    winner = min(eligible,key=lambda r:(-metrics(r)[0],*metrics(r)[1:],
        r['median_delay_seconds'] if r['median_delay_seconds'] is not None else math.inf,
        CANDIDATES.index(r['candidate'])))
    return {**keep, 'selected': winner['candidate'], 'action': 'OFFLINE_RECOMMENDATION_ONLY',
            'reason': 'VALIDATION_ONLY_DOMINANCE_RULE'}


def select_candidate(records):
    keep = {'selected': CURRENT, 'action': 'KEEP_CURRENT', 'promotion_authorized': False}
    if len(records) != len(CANDIDATES) or {row['candidate'] for row in records} != set(CANDIDATES):
        return {**keep, 'reason': 'INSUFFICIENT_EVIDENCE'}
    cohorts = set()
    for row in records:
        if row.get('split') != 'validation':
            raise ValueError('Final evaluation data must never select a model')
        episodes = row.get('episode_ids', [])
        if (len(set(episodes)) < 8 or len(episodes) != len(set(episodes))
                or row.get('cpu_episodes', 0) < 4 or row.get('memory_episodes', 0) < 4
                or row.get('clean_bins', 0) < 120):
            return {**keep, 'reason': 'INSUFFICIENT_EVIDENCE'}
        cohorts.add(tuple(sorted(episodes)))
        for key in ('event_f1', 'row_false_alarm_ratio', 'coverage', 'median_delay_seconds'):
            value = row[key]
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                raise ValueError('Invalid validation metric')
        if any(row[key] > 1 for key in ('event_f1', 'row_false_alarm_ratio', 'coverage')):
            raise ValueError('Ratio outside [0,1]')
    if len(cohorts) != 1:
        raise ValueError('Candidate validation cohorts differ')
    eligible = [row for row in records if row['coverage'] >= 0.95 and row['row_false_alarm_ratio'] <= 0.02]
    if not eligible:
        return {**keep, 'reason': 'NO_CANDIDATE_MEETS_CONSTRAINTS'}
    ordered = sorted(eligible, key=lambda row: (-row['event_f1'], row['median_delay_seconds'],
                                              CANDIDATES.index(row['candidate'])))
    winner = ordered[0]
    current = next(row for row in records if row['candidate'] == CURRENT)
    if winner['candidate'] == CURRENT or winner['event_f1'] - current['event_f1'] < 0.05:
        return {**keep, 'reason': 'NO_PREDECLARED_IMPROVEMENT'}
    return {'selected': winner['candidate'], 'action': 'OFFLINE_RECOMMENDATION_ONLY',
            'reason': 'VALIDATION_RULE', 'promotion_authorized': False}
