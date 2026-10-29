"""Synthetic aggregate records only; no data loading, fitting or promotion."""
import copy

import pytest

from chaosgen.evaluation.lab_model_selection import CANDIDATES
from chaosgen.evaluation.lab_selection_review import review_selection
from chaosgen.ml.lab_local_bundle import CONTRACT


def evidence():
    ids = ['synthetic-validation-' + str(x) for x in range(8)]
    return {'schema': 'lab-offline-selection-evidence/1', 'contract': copy.deepcopy(CONTRACT),
        'validation_episode_ids': ids, 'final_episode_ids': ['synthetic-final-' + str(x) for x in range(8)],
        'records': [{'candidate': candidate, 'split': 'validation', 'episode_ids': ids.copy(),
            'cpu_episodes': 4, 'memory_episodes': 4, 'clean_bins': 120,
            'event_f1': score, 'row_false_alarm_ratio': .01, 'coverage': 1., 'median_delay_seconds': 60.}
            for candidate, score in zip(CANDIDATES, (.6, .8, .7))]}


def test_missing_evidence_keeps_current_and_valid_synthetic_records_only_recommend():
    data = evidence(); data['records'] = []
    assert review_selection(data)['action'] == 'KEEP_CURRENT'
    result = review_selection(evidence())
    assert result['selected'] == 'per_service_median_iqr'
    assert result['action'] == 'OFFLINE_RECOMMENDATION_ONLY' and not result['promotion_authorized']


def test_public_unknown_unit_contract_cannot_select_lab_model():
    data = evidence(); data['contract'] = {'version': 'eadro-tt-2022-native-v1', 'lane': 'local_only_unknown'}
    assert review_selection(data)['reason'] == 'UNSUPPORTED_PROFILE'


@pytest.mark.parametrize('mutation', ['overlap', 'final', 'cohort', 'nan_count', 'bool_count', 'partition'])
def test_provenance_and_counts_fail_closed(mutation):
    data = evidence()
    if mutation == 'overlap': data['final_episode_ids'][0] = data['validation_episode_ids'][0]
    elif mutation == 'final': data['records'][0]['split'] = 'final'
    elif mutation == 'cohort': data['records'][0]['episode_ids'][0] = 'undeclared'
    elif mutation == 'nan_count': data['records'][0]['cpu_episodes'] = float('nan')
    elif mutation == 'bool_count': data['records'][0]['cpu_episodes'] = True
    else: data['records'][0]['memory_episodes'] = 5
    with pytest.raises(ValueError): review_selection(data)


def test_no_predeclared_improvement_keeps_baseline():
    data = evidence()
    for row in data['records']: row['event_f1'] = .6
    assert review_selection(data)['action'] == 'KEEP_CURRENT'
