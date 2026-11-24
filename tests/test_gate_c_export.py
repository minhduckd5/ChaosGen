"""Synthetic export refusal and output-boundary checks; no real requests."""
import hashlib
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest


def setup(tmp_path, monkeypatch, approved=False):
    source = Path(__file__).resolve().parents[1]/'scripts/export_gate_c_aggregates.py'
    spec = importlib.util.spec_from_file_location('export_test', source)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    monkeypatch.setattr(module, 'ROOT', tmp_path)
    old = tmp_path/'scratch/gate-c-review-20261030'; old.mkdir(parents=True)
    (old/'export-plan.json').write_text(json.dumps({'requests': [{'role': role, 'query': 'synthetic'} for role in ('resources', 'resources_clock')]}))
    catalogue = tmp_path/'catalogue.json'
    catalogue.write_text(json.dumps({'catalogue': [{'name': name, 'source': 'prometheus', 'query': 'synthetic'} for name in module.REQUIRED]}))
    args = ['export', '--catalogue', str(catalogue), '--catalogue-sha256', hashlib.sha256(catalogue.read_bytes()).hexdigest(),
            '--start', '2026-10-24T00:00:00+07:00', '--end', '2026-10-24T00:01:00+07:00',
            '--output', str(tmp_path/'scratch/output')]
    if approved: args.append('--approved')
    import sys
    monkeypatch.setattr(sys, 'argv', args)
    monkeypatch.setattr(module.time, 'time', lambda: 1793400000)
    return module, args


def test_export_preview_does_not_create_output_or_request(tmp_path, monkeypatch):
    module, args = setup(tmp_path, monkeypatch)
    monkeypatch.setattr(module.urllib.request, 'build_opener', lambda *a: pytest.fail('preview connected'))
    module.main()
    assert not (tmp_path/'scratch/output').exists()


def test_export_rejects_query_catalogue_drift_before_connecting(tmp_path, monkeypatch):
    module, args = setup(tmp_path, monkeypatch, True)
    args[4] = '0'*64
    with pytest.raises(ValueError, match='catalogue changed'): module.main()


def test_export_rejects_unsafe_labels_and_preserves_failure_receipt(tmp_path, monkeypatch):
    module, args = setup(tmp_path, monkeypatch, True)
    class Response:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self, maximum):
            return json.dumps({'status': 'success', 'data': {'resultType': 'matrix',
                'result': [{'metric': {'message': 'synthetic-denied'}, 'values': []}]}}).encode()
    monkeypatch.setattr(module.urllib.request, 'build_opener', lambda *a: SimpleNamespace(open=lambda *a, **k: Response()))
    with pytest.raises(ValueError, match='Unapproved label'): module.main()
    manifest = json.loads((tmp_path/'scratch/output/manifest.json').read_bytes())
    assert manifest['status'] == 'PARTIAL_STOPPED_NO_RETRY' and not manifest['files']
