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
from chaosgen.analysis.advisor_presenter import gatekeeper_rows
from chaosgen.schemas.incidents import IncidentCandidate, IncidentVerdict
from chaosgen.schemas.scenarios import (
    AdvisorReport,
    AnomalyCluster,
    AnomalySeverity,
    AnomalySummary,
)
from tests.test_advisor_pipeline_integration import FakeProvider, _good_describe_payload


def test_coredns_is_non_injectable() -> None:
    # MODIFIED: reserved telemetry entity must never become a chaos target.
    assert is_non_injectable_service("_system")
    assert is_non_injectable_service("coredns")
    assert is_non_injectable_service("kube-dns")
    assert is_non_injectable_service("kube-proxy")
    assert not is_non_injectable_service("cartservice")
    assert not is_non_injectable_service("frontend")


def test_observability_collectors_remain_triage_only() -> None:
    # MODIFIED: live log identities are valid triage signals but not inject targets.
    assert is_non_injectable_service("otelcol-contrib")
    assert is_non_injectable_service("promtail-onprem")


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


def test_transient_does_not_receive_compiler_actionability_reason() -> None:
    cand = IncidentCandidate(
        cluster_id=8,
        frequency=9.4,
        severity=0.25,
        service_target="frontend",
        verdict=IncidentVerdict.TRANSIENT,
        rationale="low severity",
    )
    result = apply_chaos_eligibility(
        [cand],
        target_roles={},
        namespace="default",
        require_role=True,
    )[0]
    assert result.verdict == IncidentVerdict.TRANSIENT
    assert "chaos_blocked_reason" not in result.metadata
    assert gatekeeper_rows(AdvisorReport(anomalies_found=1, incident_candidates=[result]))[0][
        "downstream"
    ] == "monitor only"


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
    assert blocked.verdict == IncidentVerdict.ELIGIBLE
    assert blocked.passes_downstream is False
    assert report.descriptions == []
    assert report.generated_experiments == []


def test_live_unknown_role_stays_in_triage() -> None:
    # MODIFIED: REAL anomaly attribution does not authorize an arbitrary workload.
    candidate = IncidentCandidate(
        cluster_id=2, frequency=2.5, severity=0.73,
        service_target="loadgenerator", verdict=IncidentVerdict.REAL, rationale="real",
    )
    result = apply_chaos_eligibility(
        [candidate], target_roles={}, namespace="default", require_role=True,
    )[0]
    assert result.verdict == IncidentVerdict.REAL
    assert result.passes_downstream is False
    assert "no verified workload role" in result.metadata["chaos_blocked_reason"]
    rows = gatekeeper_rows(AdvisorReport(anomalies_found=1, incident_candidates=[result]))
    assert rows[0]["downstream"] == "needs target evidence"
    assert "no verified workload role" in rows[0]["actionability_reason"]


def test_system_entity_cannot_be_overridden_by_application_role() -> None:
    # MODIFIED: accidental role config cannot convert an internal entity to a workload.
    candidate = IncidentCandidate(
        cluster_id=4, frequency=2.5, severity=0.73,
        service_target="_system", verdict=IncidentVerdict.REAL, rationale="real",
    )
    blocked = apply_chaos_eligibility(
        [candidate], target_roles={"default/_system": "application"},
        namespace="default", require_role=True,
    )[0]
    assert blocked.passes_downstream is False
    assert "non-injectable" in blocked.metadata["chaos_blocked_reason"]


def test_only_explicit_application_role_can_generate() -> None:
    # MODIFIED: role policy applies to all names, not only loadgenerator.
    candidates = [
        IncidentCandidate(
            cluster_id=index, frequency=2.5, severity=0.73,
            service_target=name, verdict=IncidentVerdict.REAL, rationale="real",
        )
        for index, name in enumerate(("traffic-worker", "cartservice"), 1)
    ]
    result = apply_chaos_eligibility(
        candidates,
        target_roles={"default/traffic-worker": "traffic_source", "default/cartservice": "application"},
        namespace="default", require_role=True,
    )
    assert result[0].passes_downstream is False
    assert result[1].passes_downstream is True


def test_traffic_source_can_be_explicit_experiment_subject() -> None:
    # MODIFIED: operator intent can make a traffic source the actual subject.
    candidate = IncidentCandidate(
        cluster_id=3, frequency=2.5, severity=0.73,
        service_target="loadgenerator", verdict=IncidentVerdict.REAL, rationale="real",
    )
    result = apply_chaos_eligibility(
        [candidate], target_roles={"default/loadgenerator": "experiment_subject"},
        namespace="default", require_role=True,
    )[0]
    assert result.passes_downstream is True


def test_role_authorization_is_connect_profile_scoped() -> None:
    # MODIFIED: authorization from one cluster must not apply to another.
    candidate = IncidentCandidate(
        cluster_id=1, frequency=2.5, severity=0.73,
        service_target="cartservice", verdict=IncidentVerdict.REAL, rationale="real",
    )
    roles = {"connect-kubernetes:profile-a|default/cartservice": "application"}
    allowed = apply_chaos_eligibility(
        [candidate], target_roles=roles, namespace="default",
        require_role=True, infra_id="connect-kubernetes:profile-a",
    )[0]
    blocked = apply_chaos_eligibility(
        [candidate], target_roles=roles, namespace="default",
        require_role=True, infra_id="connect-kubernetes:profile-b",
    )[0]
    assert allowed.passes_downstream is True
    assert blocked.passes_downstream is False


def test_live_pipeline_keeps_unclassified_loadgenerator_in_triage() -> None:
    # MODIFIED: all generation branches are skipped before LLM execution.
    clusters = [AnomalyCluster(
        cluster_id=2, severity=AnomalySeverity.HIGH,
        affected_services=["loadgenerator"], sample_count=60, dominant_features=[],
    )]
    summaries = [AnomalySummary(
        service_name="loadgenerator", top_features=[], severity=0.73,
        time_window="t", source_cluster_id=2,
    )]
    settings = ChaosGenSettings()
    settings.inject.enabled = True
    report = run_advisor_pipeline(
        clusters, summaries, settings=settings, lookback_hours=24,
        skip_gatekeeper=True, generate_chaos=True,
    )
    assert report.incident_candidates[0].verdict == IncidentVerdict.ELIGIBLE
    assert report.incident_candidates[0].passes_downstream is False
    assert report.descriptions == []
    assert report.generated_experiments == []
