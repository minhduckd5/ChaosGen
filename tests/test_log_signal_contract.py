"""Public line rates and both live query surfaces share one versioned definition."""

import re

import pytest

from chaosgen.telemetry.guided_discovery import wrap_loki_log_error, wrap_loki_log_volume
from chaosgen.telemetry.log_signal_contract import (
    LOG_ERROR_REGEX,
    LOG_RATE_WINDOW_SECONDS,
    build_loki_line_rate_query,
    count_log_rates,
    log_signal_contract,
)
from chaosgen.telemetry.pack_loader import resolve_packs


def _compact(query: str) -> str:
    return re.sub(r"\s+", "", query)


# MODIFIED: A pack and Guided Discovery must emit the same LogQL semantics.
def test_loki_pack_and_guided_queries_share_the_contract():
    pack = resolve_packs("boutique", extra_packs=["loki_system"], namespace="default")
    by_signal = {query.signal: query.query for query in pack.loki}
    selector = '{namespace="default", app=~".+"}'
    assert _compact(by_signal["log_volume"]) == _compact(
        build_loki_line_rate_query(selector, errors_only=False)
    )
    assert _compact(by_signal["log_error_rate"]) == _compact(
        build_loki_line_rate_query(selector, errors_only=True)
    )
    assert _compact(wrap_loki_log_volume("default", [])) == _compact(by_signal["log_volume"])
    assert _compact(wrap_loki_log_error("default", [])) == _compact(by_signal["log_error_rate"])


# MODIFIED: Public event counting uses the same 60-second denominator and error regex.
def test_public_log_rate_counts_lines_per_second_without_inventing_coverage():
    entries = [(40.0, "normal"), (61.0, "error: timeout"),
               (80.0, "recovered"), (120.0, "CRITICAL retry")]
    assert count_log_rates(entries, evaluation_time=120.0, coverage_verified=False) is None
    volume, error = count_log_rates(entries, evaluation_time=120.0, coverage_verified=True)
    assert volume == pytest.approx(3 / LOG_RATE_WINDOW_SECONDS)
    assert error == pytest.approx(2 / LOG_RATE_WINDOW_SECONDS)
    contract = log_signal_contract()
    assert contract["error_regex"] == LOG_ERROR_REGEX
    assert contract["window_bounds"] == "(evaluation_time - window_seconds, evaluation_time]"
