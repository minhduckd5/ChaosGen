"""Offline validation-only ranking; never fits, loads or promotes a model."""
import math

CANDIDATES = ('isolation_forest', 'per_service_median_iqr', 'pooled_median_iqr')
CURRENT = 'isolation_forest'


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
