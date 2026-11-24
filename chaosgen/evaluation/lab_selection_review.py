"""Validate offline selection evidence before the existing frozen ranking rule."""
from chaosgen.evaluation.lab_model_selection import CURRENT, select_candidate
from chaosgen.ml.lab_local_bundle import CONTRACT


def review_selection(evidence):
    if evidence.get('schema') != 'lab-offline-selection-evidence/1':
        raise ValueError('Explicit offline selection evidence schema required')
    if evidence.get('contract') != CONTRACT:
        return {'selected': CURRENT, 'action': 'KEEP_CURRENT', 'reason': 'UNSUPPORTED_PROFILE',
                'promotion_authorized': False}
    validation, final = evidence['validation_episode_ids'], evidence['final_episode_ids']
    for cohort in (validation, final):
        if (not isinstance(cohort, list) or any(not isinstance(x, str) or not x.strip() for x in cohort)
                or len(set(cohort)) != len(cohort)):
            raise ValueError('Distinct nonempty episode IDs required')
    if set(validation) & set(final):
        raise ValueError('Validation/final cohorts overlap')
    for record in evidence['records']:
        if record.get('split') != 'validation' or set(record['episode_ids']) != set(validation):
            raise ValueError('Only declared validation episodes may select candidates')
        counts = [record[name] for name in ('cpu_episodes', 'memory_episodes', 'clean_bins')]
        if any(type(value) is not int or value < 0 for value in counts):
            raise ValueError('Finite nonnegative integer counts required')
        if counts[0] + counts[1] != len(validation):
            raise ValueError('CPU/memory counts must partition the validation cohort')
    return select_candidate(evidence['records'])
