"""ChaosGen machine-learning components."""

import importlib

# Names resolve on first use. Importing any submodule of this package no longer
# loads the whole package (scikit-learn, SciPy and pandas in particular).
_LAZY = {
    "FeatureEngineer": "chaosgen.ml.feature_engineering",
    "AnomalyDetector": "chaosgen.ml.anomaly_detector",
    "CanonicalFeatureMapper": "chaosgen.ml.canonical_features",
    "apply_canonical_features": "chaosgen.ml.canonical_features",
    "ClusterLabelStore": "chaosgen.ml.cluster_labels",
    "LLMAdvisor": "chaosgen.ml.llm_advisor",
    "IncidentGatekeeper": "chaosgen.ml.gatekeeper",
    "InMemoryLookbackStateStore": "chaosgen.ml.gatekeeper",
    "LookbackStateStore": "chaosgen.ml.gatekeeper",
}

__all__ = [
    "FeatureEngineer",
    "AnomalyDetector",
    "CanonicalFeatureMapper",
    "apply_canonical_features",
    "ClusterLabelStore",
    "LLMAdvisor",
    "IncidentGatekeeper",
    "InMemoryLookbackStateStore",
    "LookbackStateStore",
]


def __getattr__(name):
    module = _LAZY.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module(module), name)
    globals()[name] = value
    return value


def __dir__():
    return sorted({*globals(), *_LAZY})
