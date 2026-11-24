"""Seven physical channels to immutable lab inference and native Advisor input."""
import numpy as np
from chaosgen.ml import lab_local_bundle as lab
from chaosgen.schemas.scenarios import AnomalySummary


class LabReplayAdapter:
    def __init__(self, bundle, *, manifest_sha256):
        self.bundle, self.manifest_sha256 = bundle, manifest_sha256

    @classmethod
    def load(cls, directory, *, manifest_sha256):
        return cls(lab.load(directory, manifest_sha256=manifest_sha256), manifest_sha256=manifest_sha256)

    def infer(self, raw, *, service, binding, candidate='isolation_forest'):
        if candidate not in self.bundle['models']:
            raise ValueError('UNSUPPORTED_CANDIDATE')
        # The existing arithmetic emits masks too; predictors remain the 28 named values.
        frame = lab.features(raw).loc[:, list(lab.COLUMNS)]
        scored = lab.score(self.bundle, frame, service=service, binding=binding)
        if scored.empty or scored.iloc[-1]['status'] != 'SCOREABLE':
            return {'status': 'UNKNOWN', 'summary': None, 'source': 'replay', 'model_manifest': self.manifest_sha256}
        latest = scored.iloc[-1]
        score = float(latest[candidate])
        threshold = float(self.bundle['thresholds'][candidate]['value'])
        if not np.isfinite([score, threshold]).all():
            raise ValueError('NONFINITE_MODEL_OUTPUT')
        result = {'status': 'ANOMALOUS' if latest[candidate + '__alarm'] else 'BELOW_THRESHOLD',
                  'candidate': candidate, 'score': score, 'threshold': threshold,
                  'timestamp_utc': frame.index[-1].isoformat(), 'source': 'replay',
                  'model_manifest': self.manifest_sha256, 'summary': None}
        if latest[candidate + '__alarm']:
            summary = AnomalySummary(service_name=service, top_features=[], severity=0.5,
                source_cluster_id=lab.SERVICES.index(service), time_window=frame.index[-1].isoformat(), evidence={
                    'model': {'candidate': candidate, 'score': score, 'threshold': threshold,
                              'manifest_sha256': self.manifest_sha256, 'severity_is_display_only': True},
                    'resource_channels': {name: {'value': float(raw.iloc[-1][name]), 'unit': unit}
                                          for name, unit in zip(lab.CHANNELS, lab.UNITS)},
                    'provenance': {'source': 'replay', 'cause_established': False,
                                   'latency_evidence_available': False,
                                   'cluster_id_semantics': 'stable service ordinal, not learned clustering'}})
            result['summary'] = summary.model_dump(mode='json')
        return result
