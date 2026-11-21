"""ChaosGen evaluation: verdicts, KPIs, run catalogs and evidence."""

import importlib

# Names resolve on first use so importing one evaluation module does not load them all.
_LAZY = {
    "CtkRunSummary": "chaosgen.evaluation.ctk_journal",
    "parse_ctk_journal": "chaosgen.evaluation.ctk_journal",
    "build_verdict_from_ctk_run": "chaosgen.evaluation.ctk_verdict",
    "KPITracker": "chaosgen.evaluation.kpi_tracker",
    "ABComparator": "chaosgen.evaluation.ab_comparator",
    "ExpectationVerdictEngine": "chaosgen.evaluation.expectation_verdict",
    "ExpectationVerdictReport": "chaosgen.evaluation.expectation_verdict",
    "build_run_records": "chaosgen.evaluation.run_catalog",
    "record_from_journal": "chaosgen.evaluation.run_catalog",
    "record_from_verdict": "chaosgen.evaluation.run_catalog",
    "scan_journal_directory": "chaosgen.evaluation.run_catalog",
    "fetch_and_cache_run": "chaosgen.evaluation.run_telemetry",
    "load_cached_run_telemetry": "chaosgen.evaluation.run_telemetry",
    "AlignmentOutcome": "chaosgen.evaluation.verdict_alignment",
    "build_alignment_report": "chaosgen.evaluation.verdict_alignment",
    "classify_alignment": "chaosgen.evaluation.verdict_alignment",
    "render_alignment_markdown": "chaosgen.evaluation.verdict_alignment",
    "score_features_window": "chaosgen.evaluation.verdict_alignment",
    "write_alignment_artifacts": "chaosgen.evaluation.verdict_alignment",
}

__all__ = list(_LAZY)


def __getattr__(name):
    module = _LAZY.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module(module), name)
    globals()[name] = value
    return value


def __dir__():
    return sorted({*globals(), *_LAZY})
