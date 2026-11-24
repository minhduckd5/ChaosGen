"""ChaosGen telemetry ingestion."""

import importlib

# Names resolve on first use. Importing any submodule of this package no longer
# loads the whole package (scikit-learn, SciPy and pandas in particular).
_LAZY = {
    "PrometheusClient": "chaosgen.ingestion.prometheus_client",
    "LokiClient": "chaosgen.ingestion.loki_client",
    "TelemetryCollector": "chaosgen.ingestion.collector",
    "ExportLoader": "chaosgen.ingestion.export_loader",
    "build_telemetry_collector": "chaosgen.ingestion.telemetry_factory",
    "check_live_stack": "chaosgen.ingestion.telemetry_factory",
    "analyze_dataset": "chaosgen.ingestion.analysis",
}

__all__ = [
    "PrometheusClient",
    "LokiClient",
    "TelemetryCollector",
    "ExportLoader",
    "build_telemetry_collector",
    "check_live_stack",
    "analyze_dataset",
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
