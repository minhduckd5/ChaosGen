"""Grounding and demo eligibility use fabricated numeric evidence only."""

import copy

import pandas as pd
import pytest
from pydantic import ValidationError

from chaosgen.advisor.grounding import EvidenceAdvice, check_advice
from chaosgen.advisor.llm_advisor import LLMAdvisor
from chaosgen.api.telemetry_review import _summaries
from chaosgen.ingestion import lab_domain_bundle as b
from chaosgen.ml.lab_candidate_analysis import alarm_rates, measured_evidence
from chaosgen.ml.lab_domain_candidate import score_frame
from chaosgen.ml.lab_domain_window import build_features
from chaosgen.schemas.scenarios import AdvisorReport, AnomalySummary
from tests.test_lab_domain_candidate import artifacts, candidate, frame
from tests.test_lab_domain_window import fixture_registration, fixture_response


def summary():
    return AnomalySummary(service_name="frontend", top_features=[], severity=0.5,
                          time_window="synthetic-window", source_cluster_id=0,
                          evidence={"model": {"score": 0.6}, "feature_1": {"value": 0.01, "unit": "cores"}})


def test_evidence_is_not_log_error_and_survives_api_serialization():
    value = summary()
    assert "Error pattern:" not in value.to_prompt_block()
    assert "not log patterns" in value.to_prompt_block()
    assert _summaries(AdvisorReport(anomalies_found=1, summaries=[value]))[0]["evidence"] == value.evidence


@pytest.mark.parametrize("change", [
    {"observation_ids": ["invented_latency"]}, {"target": "other-service"},
    {"observation_ids": ["model", "model"]},
    {"insufficient_data": True, "proposed_fault": "network_latency"},
    {"insufficient_data": False, "observation_ids": []},
])
def test_unsupported_claims_fail_before_use(change):
    data = dict(target="frontend", observation_ids=["model"], insufficient_data=True)
    data.update(change)
    audit = check_advice(summary(), EvidenceAdvice(**data))
    assert not audit["passed"]
    assert audit["unsupported_claims"]
    assert audit["observations"] == {}
    assert audit["proposed_fault"] is None


def test_free_form_historical_claim_is_rejected_by_schema():
    with pytest.raises(ValidationError):
        EvidenceAdvice(target="frontend", observation_ids=["model"], insufficient_data=True,
                       rationale="Observed a latency incident")


def test_actual_advisor_path_accepts_abstention_without_forced_fault():
    class Provider:
        def complete(self, system_prompt, user_prompt, response_model):
            assert "Never" in system_prompt and "insufficient_data=true" in system_prompt
            assert "feature_1" in user_prompt
            return response_model(target="frontend", observation_ids=["feature_1"], insufficient_data=True)

    advisor = LLMAdvisor(provider=Provider())
    assert advisor.interpret_anomalies([summary()]) == []
    assert advisor.grounding_audits[0]["passed"]
    assert advisor.grounding_audits[0]["observations"]["feature_1"]["unit"] == "cores"


@pytest.mark.parametrize("invalid", [True, False])
def test_advisor_only_emits_checked_prospective_hypothesis(invalid):
    class Provider:
        def complete(self, **kwargs):
            return EvidenceAdvice(target="frontend", observation_ids=["invented" if invalid else "model"],
                                  insufficient_data=False, proposed_fault="network_latency")

    advisor = LLMAdvisor(provider=Provider())
    result = advisor.interpret_anomalies([summary()])
    assert len(result) == (0 if invalid else 1)
    if result:
        assert "Prospective experiment only" in result[0].rationale
        assert "Cause and incident impact are not established" in result[0].rationale


def test_alarm_rate_excludes_unknown_and_unscoreable_is_null():
    scores = pd.DataFrame({"entity": ["a"] * 4 + ["b"],
                           "status": ["ANOMALOUS", "BELOW_THRESHOLD", "UNKNOWN", "UNKNOWN", "UNKNOWN"]})
    rates = alarm_rates(scores)
    assert rates[0]["alarm_rate"] == 0.5
    assert rates[0]["scoreable"] == 2
    assert rates[1]["alarm_rate"] is None


def test_measured_feature_has_physical_unit_not_z_score_or_attribution(artifacts):
    rows = frame()
    selected = candidate(artifacts)
    scores = score_frame(rows, selected)
    evidence = measured_evidence(rows, scores[scores.status == "ANOMALOUS"], selected)
    assert evidence["feature_1"]["value"] == 0.6
    assert evidence["feature_1"]["unit"] == "cores"
    assert evidence["feature_1"]["baseline_median"] == 0
    assert evidence["model"]["cause_established"] is False


@pytest.mark.parametrize("bad", [None, "gap", "count", "clock", "reset", "orphan_bucket"])
def test_http_demo_consistency_requires_clocks_count_bucket_and_grid(bad):
    reg = fixture_registration()
    items = [{"request": q, "response": fixture_response(q)} for q in b.plan_requests(reg)]
    for item in items:
        role = item["request"]["role"]
        if role.startswith("pipeline_"):
            item["response"]["data"]["result"] = []
        series = item["response"]["data"]["result"]
        if not series:
            continue
        if role == "buckets" and bad == "count":
            for row in series:
                for n, point in enumerate(row["values"]):
                    point[1] = str(float(point[1]) + n * 10)
        if role == "count" and bad in ("gap", "reset"):
            for row in series:
                if bad == "gap":
                    row["values"] = []
                else:
                    for n, point in enumerate(row["values"]):
                        point[1] = str(10000 - n)
        if role == "count_sample_timestamp" and bad == "clock":
            series.clear()
        if role == "buckets" and bad == "orphan_bucket":
            extra = copy.deepcopy(series[0])
            extra["metric"]["http_status"] = "500"
            series.append(extra)
    strict, diagnostics = build_features(reg, items)
    assert strict.errors__mean.isna().all()
    assert diagnostics["complete_http_slots"] == 0
    demo, diagnostics = build_features(reg, items, demo_http_consistency=True)
    assert diagnostics["http_coloss_excluded"] is False
    assert diagnostics["complete_http_slots"] == 0
    if bad is None:
        assert diagnostics["http_eligible_slots"] > 0
        assert demo.errors__mean.notna().any()
    else:
        assert diagnostics["http_eligible_slots"] == 0
        assert demo.errors__mean.isna().all()
