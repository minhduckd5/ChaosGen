"""Synthetic-only checks; no saved lab evidence, training or network access."""
from datetime import datetime
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest


def script(name):
    path = Path(__file__).resolve().parents[1] / 'scripts' / (name + '.py')
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_ratio_does_not_recover_integer_raw_counts():
    module = script('prepare_gate_c_review')
    row = module.estimate({'signals': {'errors': 1/193, 'traffic': 193/90},
                          'scrape_intervals': {'otel-collector': 30}, 'collected_at': 0})
    assert row['raw_5xx'] == row['raw_total'] == 'UNKNOWN'
    assert row['estimated_5xx'] == pytest.approx(4/3)
    assert row['estimated_total'] == pytest.approx(193*4/3)
    for ratio in (float('nan'), -1, 2):
        with pytest.raises(ValueError):
            module.estimate({'signals': {'errors': ratio, 'traffic': 2},
                             'scrape_intervals': {'otel-collector': 30}, 'collected_at': 0})


def test_anchor_candidates_do_not_certify_windows_and_apply_raw_support_margin():
    module = script('prepare_gate_c_review')
    anchor = datetime.fromisoformat('2026-11-01T08:00:00+07:00')
    start = anchor.timestamp() - 86400
    result = module.candidate(anchor, [{'episode': 'synthetic',
        'conservative_exclude_start_epoch': start-80, 'conservative_exclude_end_epoch': start-70}])
    assert not result['selected'] and len(result['support_candidates']) == 14
    assert result['support_candidates'][0]['known_exclusion_overlap'] == ['synthetic']
    assert all(r['eligibility'].startswith('UNKNOWN') for r in result['support_candidates'])
    with pytest.raises(ValueError):
        module.candidate(anchor.replace(tzinfo=None), [])


def test_review_outputs_are_idempotent_and_never_overwritten(tmp_path):
    module = script('prepare_gate_c_review')
    path = tmp_path / 'review.json'
    module.save(path, {'status': 'DRAFT'})
    original = path.read_bytes()
    module.save(path, {'status': 'DRAFT'})
    assert path.read_bytes() == original
    with pytest.raises(ValueError):
        module.save(path, {'status': 'APPROVED'})
    assert path.read_bytes() == original


def test_calm_review_uses_explicit_export_and_refuses_escape(tmp_path):
    module = script('review_lab_calm_export')
    manifest = tmp_path / 'manifest.json'
    manifest.write_text(json.dumps({'end_epoch': module.CUTOFF+60, 'files': []}))
    result = module.review(export=tmp_path)
    assert result['eligible_minute_bins'] == 0
    assert result['manifest_sha256'] == hashlib.sha256(manifest.read_bytes()).hexdigest()
    manifest.write_text(json.dumps({'files': [{'path': '../outside.json', 'end': module.CUTOFF+60}]}))
    with pytest.raises(ValueError, match='out_of_scope_path'):
        module.load(tmp_path)


def test_training_reads_explicit_export_pin_before_any_numeric_preparation(tmp_path):
    module = script('train_lab_local_bundle')
    (tmp_path / 'manifest.json').write_text('{}')
    review = {'selected_portions': {'learning': {'start': '2026-10-29T08:00:00+07:00',
                                                'end': '2026-10-29T09:44:00+07:00'}},
              'manifest_sha256': '0'*64}
    with pytest.raises(ValueError, match='Reviewed export pin changed'):
        module.prepare_physical(review, {}, tmp_path)


def test_exclusions_cover_raw_endpoints_and_reject_insufficient_margins(tmp_path):
    module = script('review_lab_calm_export')
    onset = datetime.fromisoformat('2026-10-29T08:00:00+07:00').timestamp()
    event = {'actual_label': {'onset_utc': '2026-10-29T01:00:00+00:00',
                              'removed_utc': '2026-10-29T01:02:00+00:00'},
             'conservative_exclude_start_epoch': onset-420,
             'conservative_exclude_end_epoch': onset+120+840}
    record = {'schema': 'manual-fault-exclusion-record/2', 'events': [event]}
    intervals = module.exclusion_intervals(json.dumps(record))
    end = event['conservative_exclude_end_epoch']
    assert module.support_excluded(end+150, intervals)
    assert not module.support_excluded(end+151, intervals)
    event['conservative_exclude_end_epoch'] -= 1
    with pytest.raises(ValueError, match='insufficient'):
        module.exclusion_intervals(json.dumps(record))


def test_review_masks_exclusions_before_examining_other_support(tmp_path):
    module = script('review_lab_calm_export')
    (tmp_path/'manifest.json').write_text(json.dumps({'end_epoch': module.CUTOFF+60, 'files': []}))
    onset = datetime.fromtimestamp(module.CUTOFF, module.LOCAL)
    end = onset.timestamp()+120
    ledger = {'schema': 'manual-fault-exclusion-record/2', 'events': [
        {'actual_label': {'onset_utc': onset.isoformat(),
                          'removed_utc': datetime.fromtimestamp(end, module.LOCAL).isoformat()},
         'conservative_exclude_start_epoch': onset.timestamp()-420,
         'conservative_exclude_end_epoch': end+840}]}
    path = tmp_path/'exclusions.json'; path.write_text(json.dumps(ledger))
    result = module.review(export=tmp_path, exclusions=path)
    assert result['selected_portions'] is None
    assert result['quality_rejected_bins_by_first_reason'] == {'raw_support_overlaps_fault_exclusion': 1}
    assert result['exclusions_sha256'] == hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize('with_ledger', [False, True])
def test_training_cli_refuses_missing_or_changed_exclusion_pin(tmp_path, monkeypatch, with_ledger):
    module = script('train_lab_local_bundle')
    review = tmp_path/'review.json'; review.write_text(json.dumps({'exclusions_sha256': '0'*64}))
    dependencies = tmp_path/'site-packages'; dependencies.mkdir()
    argv = ['train', '--train', '--review', str(review), '--review-sha256', hashlib.sha256(review.read_bytes()).hexdigest(),
            '--output', str(tmp_path/'bundle'), '--dependencies', str(dependencies),
            '--pod-resources', str(tmp_path/'unused.json'), '--pod-resources-sha256', '0'*64]
    if with_ledger:
        ledger = tmp_path/'exclusions.json'; ledger.write_text('{}')
        argv += ['--exclusions', str(ledger)]
    monkeypatch.setattr(module.sys, 'argv', argv)
    with pytest.raises(SystemExit) as error:
        module.main()
    assert error.value.code == 2
    assert not (tmp_path/'bundle').exists()
