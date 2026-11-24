"""Chaos Advisor: telemetry analysis to executable chaos experiment generation.

Pipeline: TelemetryCollector -> FeatureEngineer -> AnomalyDetector
          -> run_advisor_pipeline (gatekeeper -> describer -> LLM -> generate)
"""

import importlib

# Names resolve on first use. Importing any submodule of this package no longer
# loads the whole package (scikit-learn, SciPy and pandas in particular).
_LAZY = {
    "ChaosAdvisor": "chaosgen.advisor.facade",
    "ManifestWriter": "chaosgen.advisor.manifest_writer",
    "run_advisor_pipeline": "chaosgen.advisor.pipeline",
    "ChaosGenSettings": "chaosgen.config.settings",
    "load_settings": "chaosgen.config.settings",
    "TelemetryCollector": "chaosgen.ingestion.collector",
    "AnomalyDetector": "chaosgen.ml.anomaly_detector",
    "apply_canonical_features": "chaosgen.ml.canonical_features",
    "FeatureEngineer": "chaosgen.ml.feature_engineering",
    "TargetSpec": "chaosgen.schemas.faults",
    "AdvisorReport": "chaosgen.schemas.scenarios",
    "SafetyPolicy": "chaosgen.safety.governance",
}

__all__ = [
    "ChaosAdvisor",
    "ManifestWriter",
    "run_advisor_pipeline",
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
