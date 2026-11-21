"""Explicit local-resource training/export and immutable, no-fit inference."""
from __future__ import annotations

import hashlib
import importlib.metadata
import io
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest

from chaosgen.evaluation.adaptive_benchmark import FittedDetector, calibrate
from chaosgen.evaluation.local_numeric import CHANNELS, rolling_native
from chaosgen.ml.feature_contract import STATS

DOMAIN = 'online-boutique-lab-pod-resource/1'
SERVICES = ('recommendationservice', 'productcatalogservice', 'paymentservice', 'shippingservice')
UNITS = ('cores', 'cores', 'cores', 'bytes', 'bytes', 'bytes_per_second', 'bytes_per_second')
COLUMNS = tuple(f'lab_resource__{channel}__{stat}' for channel in CHANNELS for stat in STATS)
CONTRACT = {'version': DOMAIN, 'columns': list(COLUMNS), 'channels': dict(zip(CHANNELS, UNITS)),
            'cadence_seconds': 60, 'window_bins': 6, 'minimum_bins': 3,
            'statistics': list(STATS), 'std_ddof': 0, 'roc': 'one-bin difference',
            'counters': 'nonnegative differences divided by advancing source sample elapsed time',
            'gauge': 'end-of-minute evaluated working-set/usage snapshot, not a one-minute mean',
            'masks': 'quality metadata only; never predictor columns',
            'scale_floor': 'max(max(abs(fit_values))*1e-9,1e-12), per feature; fixed numerical guard',
            'scope': 'four declared services; no shared transfer or automatic runtime promotion'}
CONTRACT['resource_accounting'] = 'Pod-root CPU/memory, including owned capped helper; never container/POD mixed sums'
INVENTORY_CONTRACT = {**CONTRACT, 'scope': 'explicit reviewed service inventory; no automatic runtime promotion'}
CONTRACTS = {'lab-local-bundle/1': CONTRACT, 'lab-local-bundle/2': INVENTORY_CONTRACT}
CPU_SCHEMA = 'microservices-cpu-bundle/1'
CPU_COLUMNS = tuple(f'cpu_cores__{stat}' for stat in STATS)
CPU_CONTRACT = {
    'version': 'microservices-cpu/1', 'columns': list(CPU_COLUMNS), 'units': 'cores',
    'measurement': 'one-minute cAdvisor CPU rate for the application container',
    'cadence_seconds': 60, 'window_bins': 6, 'minimum_bins': 6,
    'std_ddof': 0, 'roc': 'one-bin difference', 'p95_interpolation': 'linear',
}
CONTRACTS[CPU_SCHEMA] = CPU_CONTRACT
POD_ROOT_CPU_SCHEMA = 'microservices-pod-root-cpu-bundle/1'
POD_ROOT_CPU_CONTRACT = {
    **CPU_CONTRACT,
    'version': 'microservices-pod-root-cpu/1',
    'measurement': 'one-minute cAdvisor CPU rate for the pod-root cgroup, including descendant CPU',
}
CONTRACTS[POD_ROOT_CPU_SCHEMA] = POD_ROOT_CPU_CONTRACT


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def versions():
    return {name: importlib.metadata.version(name) for name in ('numpy','pandas','scikit-learn','scipy','joblib')}


def features(raw):
    """Reuse the verified rolling arithmetic under a distinct physical contract."""
    if tuple(raw.columns) != CHANNELS:
        raise ValueError('Named lab channels required; no zero fill or guessing')
    native = rolling_native(raw)
    native.columns = [name.replace('native__', 'lab_resource__', 1) for name in native.columns]
    return native


def _fit(kind, values, *, domain=DOMAIN):
    center = np.median(values, axis=0)
    low, high = np.quantile(values, [.25,.75], axis=0)
    floors = np.maximum(np.abs(values).max(axis=0)*1e-9,1e-12)
    denominator = np.maximum(high-low, floors)
    estimator = None
    if kind == 'isolation_forest':
        estimator = IsolationForest(n_estimators=256, max_samples=256, contamination='auto',
                                    random_state=42, n_jobs=1)
        estimator.fit((values-center)/denominator)
    identifier = digest({'domain':domain,'kind':kind,'matrix':hashlib.sha256(values.astype('<f8').tobytes()).hexdigest()})
    return FittedDetector(kind, center, denominator, estimator, identifier)


def _matrix(frame, columns=COLUMNS):
    if (tuple(frame.columns) != columns or len(frame) < 12
            or not isinstance(frame.index,pd.DatetimeIndex) or frame.index.tz is None
            or not frame.index.is_unique or not frame.index.is_monotonic_increasing
            or not np.isfinite(frame.to_numpy(dtype=float)).all()):
        raise ValueError('Insufficient finite named features; no imputation')
    return frame.to_numpy(dtype=float)


def train(fitting, calibration, bindings, evidence, *, service_inventory=None,
          cpu_only=False, public_cpu=None, pod_root_cpu=False):
    """Healthy fit/calibration only; callers provide separate reviewed portions."""
    services = SERVICES if service_inventory is None else tuple(service_inventory)
    if (not services or any(not isinstance(name, str) or not name for name in services)
            or len(set(services)) != len(services)
            or set(fitting) != set(services) or set(calibration) != set(services)
            or set(bindings) != set(services)):
        raise ValueError('Exact reviewed service inventory required')
    if (cpu_only and service_inventory is None) or (public_cpu is not None and not cpu_only):
        raise ValueError('CPU training requires an explicit inventory and CPU-compatible inputs')
    if pod_root_cpu and (not cpu_only or public_cpu is not None):
        raise ValueError('Pod-root CPU training requires local CPU-only inputs')
    schema = CPU_SCHEMA if cpu_only else ('lab-local-bundle/1' if service_inventory is None else 'lab-local-bundle/2')
    if pod_root_cpu:
        schema = POD_ROOT_CPU_SCHEMA
    contract = CONTRACTS[schema]
    domain = contract['version']
    matrices = {name:_matrix(fitting[name], tuple(contract['columns'])) for name in services}
    cal = {name:_matrix(calibration[name], tuple(contract['columns'])) for name in services}
    for service in services:
        if (not fitting[service].index.is_unique or not calibration[service].index.is_unique
                or fitting[service].index.max() >= calibration[service].index.min()
                or (calibration[service].index.min()-fitting[service].index.max()).total_seconds() < 420):
            raise ValueError('Purged chronological fit/calibration separation required')
    pooled = np.concatenate([matrices[s] for s in services])
    if public_cpu is not None:
        public = np.asarray(public_cpu, dtype=float)
        if (public.ndim != 2 or public.shape[1] != len(CPU_COLUMNS)
                or not 0 < len(public) <= len(pooled) or not np.isfinite(public).all()):
            raise ValueError('Compatible public CPU rows must not outnumber local fit rows')
        pooled = np.concatenate((pooled, public))
    pooled_cal = np.concatenate([cal[s] for s in services])
    models = {'isolation_forest':_fit('isolation_forest',pooled,domain=domain),
              'pooled_median_iqr':_fit('median_iqr',pooled,domain=domain),
              'per_service_median_iqr':{s:_fit('median_iqr',matrices[s],domain=domain) for s in services}}
    thresholds = {name:calibrate(models[name].scores(pooled_cal))
                  for name in ('isolation_forest','pooled_median_iqr')}
    thresholds['per_service_median_iqr'] = calibrate(np.concatenate([
        models['per_service_median_iqr'][s].scores(cal[s]) for s in services]))
    return {'schema':schema,'contract':contract,'contract_sha256':digest(contract),
            'domain':domain,'bindings':bindings,'models':models,'thresholds':thresholds,
            'evidence':evidence,'versions':versions(),
            'support':{s:{'fit_rows':len(matrices[s]),'calibration_rows':len(cal[s])} for s in services}}


def score(bundle, frame, *, service, binding, domain=DOMAIN):
    """All failure paths stop; this function contains no fitting/calibration."""
    contract = CONTRACTS.get(bundle['schema'])
    if (contract is None or domain != contract['version'] or bundle['domain'] != domain
            or service not in bundle['bindings']
            or (bundle['schema'] == 'lab-local-bundle/1' and service not in SERVICES)
            or bundle['bindings'].get(service) != binding
            or bundle['contract_sha256'] != digest(contract) or bundle['contract'] != contract
            or bundle['versions'] != versions()):
        raise ValueError('UNSUPPORTED_PROFILE: scope, identity, contract or runtime mismatch')
    if tuple(frame.columns) != tuple(contract['columns']):
        raise ValueError('Exact ordered feature columns required')
    values = frame.to_numpy(dtype=float)
    valid = np.isfinite(values).all(axis=1)
    result = pd.DataFrame({'status':np.where(valid,'SCOREABLE','UNKNOWN')},index=frame.index)
    for name,model in bundle['models'].items():
        scores = np.full(len(frame),np.nan)
        if valid.any():
            selected = model[service] if name == 'per_service_median_iqr' else model
            scores[valid] = selected.scores(values[valid])
        result[name] = scores
        result[name+'__alarm'] = valid & (scores > bundle['thresholds'][name]['value'])
    return result


def export(bundle, output):
    output = Path(output)
    output.mkdir(parents=True,exist_ok=False)
    buffer = io.BytesIO()
    joblib.dump(bundle,buffer,compress=3)
    payload = buffer.getvalue()
    with (output/'bundle.joblib').open('xb') as handle: handle.write(payload)
    manifest = {key:bundle[key] for key in ('schema','contract','contract_sha256','domain','bindings',
                                          'thresholds','evidence','versions','support')}
    manifest.update({'artifact':'bundle.joblib','artifact_sha256':hashlib.sha256(payload).hexdigest(),
                     'artifact_bytes':len(payload),'runtime_promotion':False})
    content = (json.dumps(manifest,sort_keys=True,indent=2,allow_nan=False)+'\n').encode()
    with (output/'manifest.json').open('xb') as handle: handle.write(content)
    return hashlib.sha256(content).hexdigest()


def load(output, *, manifest_sha256):
    """Trusted owned artifact only: verify external manifest pin before unpickling."""
    output = Path(output)
    if (output/'manifest.json').is_symlink() or (output/'bundle.joblib').is_symlink():
        raise ValueError('Symlinked artifacts denied')
    with (output/'manifest.json').open('rb') as handle: content = handle.read(1024*1024+1)
    if len(content)>1024*1024 or hashlib.sha256(content).hexdigest()!=manifest_sha256:
        raise ValueError('Manifest pin mismatch')
    manifest = json.loads(content)
    contract = CONTRACTS.get(manifest['schema'])
    if (contract is None or manifest['domain'] != contract['version']
            or manifest['artifact']!='bundle.joblib' or manifest['versions']!=versions()
            or manifest['contract_sha256']!=digest(contract) or manifest['contract']!=contract):
        raise ValueError('Runtime/feature contract mismatch; retraining is never automatic')
    with (output/'bundle.joblib').open('rb') as handle: payload = handle.read(16*2**20+1)
    if (len(payload)>16*2**20 or len(payload)!=manifest['artifact_bytes']
            or hashlib.sha256(payload).hexdigest()!=manifest['artifact_sha256']):
        raise ValueError('Artifact pin mismatch')
    bundle = joblib.load(io.BytesIO(payload))
    for key in ('schema','domain','contract','contract_sha256','versions','bindings','thresholds','support','evidence'):
        if bundle[key]!=manifest[key]: raise ValueError('Manifest/artifact metadata mismatch')
    if bundle['schema'] in ('lab-local-bundle/2', CPU_SCHEMA, POD_ROOT_CPU_SCHEMA):
        services = set(bundle['bindings'])
        detectors = {'isolation_forest', 'pooled_median_iqr', 'per_service_median_iqr'}
        if (not services or set(bundle['support']) != services
                or set(bundle['models']) != detectors or set(bundle['thresholds']) != detectors
                or set(bundle['models']['per_service_median_iqr']) != services):
            raise ValueError('Bundle detector or service coverage differs from the inventory')
    return bundle
