"""Prospective seven-cell amendment keeps the original eight-cell gate strict."""
import copy
import json

import pytest

from chaosgen.lab.counted_admission import validate_cells, staging_design
from chaosgen.lab.counted_session import CountedSession
from tests.test_counted_session import cells, admission_inputs, Clock, FakeExecutor


def amended():
    return [cell for index, cell in enumerate(cells()) if index != 5]


def test_amendment_omits_only_the_predeclared_unavailable_cell():
    assert validate_cells('gate-c-amended7', amended())
    with pytest.raises(ValueError): validate_cells('gate-c', amended())
    with pytest.raises(ValueError): validate_cells('gate-c-amended7', cells())
    for index in (0, 1, 2, 3, 4, 6, 7):
        with pytest.raises(ValueError):
            validate_cells('gate-c-amended7', [c for i, c in enumerate(cells()) if i != index])


@pytest.mark.parametrize('change', ['dose', 'duration', 'worker', 'order'])
def test_amendment_cannot_modify_any_remaining_dose_or_order(change):
    plan = amended()
    if change == 'dose': plan[0]['identity']['dose'] = 'low'
    elif change == 'duration': plan[0]['identity']['duration_seconds'] = 30
    elif change == 'worker': plan[0]['worker'] = 'k3s-worker2'
    else: plan.reverse()
    with pytest.raises(ValueError): validate_cells('gate-c-amended7', plan)


def test_staging_retains_unavailable_evidence_but_never_stages_omitted_cell():
    plan, fit, inventory = admission_inputs()
    unavailable = fit['services']['productcatalogservice']['profiles']['low']['cells']['memory']
    unavailable.update(status='UNAVAILABLE', reasons=['DOSE_NOT_ABOVE_TWICE_FIT_SPREAD'])
    original = copy.deepcopy(fit)
    full = staging_design('gate-c', plan, fit, inventory)
    assert full['rows'][5]['saved_fit_status'] == 'UNAVAILABLE'
    reduced = staging_design('gate-c-amended7', amended(), fit, inventory)
    assert len(reduced['rows']) == 7 and all(r['saved_fit_status'] == 'ADMITTED_FIT_RULE_ONLY' for r in reduced['rows'])
    assert fit == original


@pytest.mark.parametrize('failure', [None, 'cleanup'])
def test_seven_cell_scheduler_reuses_stop_spacing_and_evidence_rules(tmp_path, failure):
    class Executor(FakeExecutor):
        def observe(self, all_cells):
            assert len(all_cells) == 7 and not self.active
            return {'passed': True}
    clock = Clock(); executor = Executor(clock, failure)
    runner = CountedSession('gate-c-amended7', amended(), tmp_path/'session', clock=clock)
    if failure:
        with pytest.raises(ValueError): runner.run(executor, owner_approved=True)
        state = json.loads((runner.directory/'session.json').read_bytes())
        assert len(executor.starts) == 1 and all(r['status'] == 'NOT_RUN' for r in state['cells'][1:])
    else:
        result = runner.run(executor, owner_approved=True)
        assert result['phase'] == 'COMPLETE' and len(executor.starts) == 7
        assert all(b[1]-a[1] >= 1200 for a, b in zip(executor.starts, executor.starts[1:]))
        assert not (runner.directory/'gate-c-attempt-06').exists()
