"""Analyze-stage chaos eligibility for non-injectable system services."""

from __future__ import annotations

from chaosgen.advisor.chaos_eligibility import (
    apply_chaos_eligibility,
    is_chaos_blocked,
    is_non_injectable_service,
)
from chaosgen.advisor.pipeline import run_advisor_pipeline
from chaosgen.advisor.scenario_describer import ScenarioDescriber
from chaosgen.config.settings import ChaosGenSettings
from chaosgen.gui.advisor_presenter import gatekeeper_rows
from chaosgen.schemas.incidents import IncidentCandidate, IncidentVerdict
from chaosgen.schemas.scenarios import (
    AdvisorReport,
    AnomalyCluster,
    AnomalySeverity,
    AnomalySummary,
)
from tests.test_advisor_pipeline_integration import FakeProvider, _good_describe_payload


def test_coredns_is_non_injectable() -> None:
    assert is_non_injectable_service("coredns")
    assert is_non_injectable_service("kube-dns")
    assert is_non_injectable_service("kube-proxy")
    assert not is_non_injectable_service("cartservice")
    assert not is_non_injectable_service("frontend")


def test_apply_blocks_passes_downstream_keeps_verdict() -> None:
    cand = IncidentCandidate(
        cluster_id=1,
        frequency=2.5,
        severity=0.73,
        service_target="coredns",
        verdict=IncidentVerdict.REAL,
        rationale="freq×sev REAL",
    )
    out = apply_chaos_eligibility([cand])
    assert len(out) == 1
    assert out[0].verdict == IncidentVerdict.REAL
    assert is_chaos_blocked(out[0])
    assert out[0].passes_downstream is False


def test_triage_downstream_label_for_blocked() -> None:
    cand = apply_chaos_eligibility(
        [
            IncidentCandidate(
                cluster_id=1,
                frequency=2.5,
                severity=0.73,
                service_target="coredns",
                verdict=IncidentVerdict.REAL,
                rationale="real",
            )
        ]
    )[0]
    report = AdvisorReport(anomalies_found=1, incident_candidates=[cand])
    rows = gatekeeper_rows(report)
    assert rows[0]["verdict"] == "REAL"
    assert rows[0]["downstream"] == "monitor only (non-injectable)"


def test_pipeline_skips_describe_and_scenarios_for_coredns() -> None:
    clusters = [
        AnomalyCluster(
            cluster_id=1,
            severity=AnomalySeverity.HIGH,
            affected_services=["coredns"],
            sample_count=60,
            dominant_features=[],
        )
    ]
    summaries = [
        AnomalySummary(
            service_name="coredns",
            top_features=[],
            severity=0.73,
            time_window="t",
            source_cluster_id=1,
        )
    ]
    describer = ScenarioDescriber(provider=FakeProvider([_good_describe_payload(1, "coredns")]))
    report = run_advisor_pipeline(
        clusters,
        summaries,
        settings=ChaosGenSettings(),
        lookback_hours=24.0,
        skip_gatekeeper=True,
        describer=describer,
        llm_advisor=None,
    )
    assert any(c.service_target == "coredns" for c in report.incident_candidates)
    blocked = next(c for c in report.incident_candidates if c.service_target == "coredns")
    assert blocked.verdict == IncidentVerdict.REAL
    assert blocked.passes_downstream is False
    assert report.descriptions == []
    assert report.generated_experiments == []
