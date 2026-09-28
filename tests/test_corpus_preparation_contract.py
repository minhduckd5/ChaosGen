from chaosgen.evaluation.corpus_contract import (
    CorpusBoundaryPolicy,
    SourceCertificationPolicy,
    Window,
    assess_log_metric_alignment,
    chronological_split,
    evaluate_source_certification,
    predeclare_source_holdouts,
    reconcile_baseline,
    reconcile_baseline_segments,
    resolve_source_holdouts,
)

BOUNDARY_POLICY = CorpusBoundaryPolicy(
    policy_id="test-boundary/1", dependency_horizon_seconds=5, settling_seconds=5,
)


def test_empty_audit_does_not_certify_healthy_baseline():
    result = reconcile_baseline([Window(10, 20)], audit_coverage=[], mutation_windows=[],
                                healthy_windows=[Window(0, 100)], boundary_policy=BOUNDARY_POLICY)
    assert not result["accepted"]
    assert result["quarantined"][0]["reasons"] == ["audit_coverage_unverified"]


def test_late_mutation_reconciles_and_duplicate_events_are_idempotent():
    args = {"windows": [Window(10, 20), Window(40, 50)],
            "audit_coverage": [Window(0, 100)], "healthy_windows": [Window(0, 100)],
            "boundary_policy": BOUNDARY_POLICY}
    before = reconcile_baseline(**args, mutation_windows=[])
    after = reconcile_baseline(**args, mutation_windows=[Window(12, 15)])
    duplicate = reconcile_baseline(**args, mutation_windows=[Window(12, 15), Window(12, 15)])
    assert len(before["accepted"]) == 2
    assert len(after["accepted"]) == 1
    assert after == duplicate
    assert before["content_hash"] != after["content_hash"]


# MODIFIED: A late mutation quarantines its support and leaves proved clean segments usable.
def test_segmented_reconciliation_preserves_clean_time_around_a_mutation():
    requested = Window(100, 500)
    args = {
        "requested": requested,
        "audit_coverage": [Window(90, 510)],
        "healthy_windows": [Window(90, 510)],
        "boundary_policy": BOUNDARY_POLICY,
    }
    before = reconcile_baseline_segments(**args, mutation_windows=[])
    after = reconcile_baseline_segments(**args, mutation_windows=[Window(200, 220)])
    duplicate = reconcile_baseline_segments(
        **args, mutation_windows=[Window(200, 220), Window(200, 220)],
    )
    assert before["accepted_seconds"] == 400
    assert after["accepted_seconds"] == 370
    assert after["quarantined_seconds"] == 30
    assert after == duplicate
    assert before["content_hash"] != after["content_hash"]


# MODIFIED: Incomplete watermark or health proof quarantines only the unsupported interval.
def test_segmented_reconciliation_quarantines_gap_and_feature_lookback():
    result = reconcile_baseline_segments(
        Window(100, 300),
        audit_coverage=[Window(90, 180), Window(220, 310)],
        healthy_windows=[Window(90, 310)],
        mutation_windows=[], boundary_policy=BOUNDARY_POLICY,
    )
    assert result["accepted_seconds"] == 155
    assert result["quarantined_seconds"] == 45
    assert any("audit_coverage_unverified" in item["reasons"]
               for item in result["quarantined"])


# MODIFIED: Adjacent attestation records form continuous proof without artificial gaps.
def test_segmented_reconciliation_merges_adjacent_proof_windows():
    result = reconcile_baseline_segments(
        Window(100, 300),
        audit_coverage=[Window(90, 200), Window(200, 310)],
        healthy_windows=[Window(90, 200), Window(200, 310)],
        mutation_windows=[], boundary_policy=BOUNDARY_POLICY,
    )
    assert result["accepted_seconds"] == 200
    assert result["quarantined_seconds"] == 0


def test_crossing_episode_and_rolling_support_are_quarantined():
    policy = CorpusBoundaryPolicy(
        policy_id="test-boundary/2", dependency_horizon_seconds=10, settling_seconds=5,
    )
    result = chronological_split([Window(i, i + 5) for i in range(0, 300, 5)],
                                 train_end=100, validation_end=200,
                                 episodes=[Window(70, 130), Window(120, 160)],
                                 boundary_policy=policy)
    assert result["sufficient_support"]
    assert result["boundary_policy"] == policy.as_dict()
    for bucket in ("train", "validation", "test"):
        for w in result[bucket]:
            assert not Window(w["start"] - 10, w["end"]).overlaps(Window(70, 160))
    assert max(w["end"] for w in result["train"]) < min(w["start"] - 10 for w in result["validation"])


def test_long_episode_reports_insufficient_holdout():
    result = chronological_split([Window(0, 40), Window(60, 90), Window(120, 150)],
                                 train_end=50, validation_end=100,
                                 episodes=[Window(1, 149)],
                                 boundary_policy=CorpusBoundaryPolicy(
                                     policy_id="test-boundary/3",
                                     dependency_horizon_seconds=10,
                                     settling_seconds=0,
                                 ))
    assert not result["sufficient_support"]


def test_zero_horizon_still_quarantines_a_window_crossing_a_boundary():
    result = chronological_split(
        [Window(0, 20), Window(20, 30), Window(30, 40)],
        train_end=10,
        validation_end=30,
        episodes=[],
        boundary_policy=CorpusBoundaryPolicy(
            policy_id="legacy-unverified", dependency_horizon_seconds=0, settling_seconds=0,
        ),
    )
    assert {tuple(item.values()) for item in result["quarantined"]} == {(0, 20)}


def test_whole_source_holdouts_are_predeclared_deterministically():
    sources = ["zeta", "alpha", "beta", "gamma"]
    first = predeclare_source_holdouts(
        sources, holdout_count=2, policy_id="holdout/1", selection_salt="frozen-v3",
    )
    reordered = predeclare_source_holdouts(
        list(reversed(sources)), holdout_count=2,
        policy_id="holdout/1", selection_salt="frozen-v3",
    )
    assert first == reordered
    assert len(first["holdout_sources"]) == 2
    assert set(first["holdout_priority"][:2]) == set(first["holdout_sources"])
    assert first["reserve_holdout_sources"] == first["holdout_priority"][2:]
    assert set(first["holdout_sources"]).isdisjoint(first["fit_candidate_sources"])
    assert set(first["holdout_sources"] + first["fit_candidate_sources"]) == set(sources)


def test_holdout_fallback_uses_only_predeclared_priority():
    assignment = predeclare_source_holdouts(
        [f"source-{index}" for index in range(10)], holdout_count=2,
        policy_id="holdout/1", selection_salt="frozen-v3",
    )
    primary = assignment["holdout_priority"][:2]
    eligibility = {
        source: {"fit_eligible": True, "evaluation_eligible": True,
                 "holdout_eligible": source != primary[0]}
        for source in assignment["holdout_priority"]
    }
    result = resolve_source_holdouts(assignment, eligibility)
    expected = [source for source in assignment["holdout_priority"]
                if eligibility[source]["holdout_eligible"]][:2]
    assert result["status"] == "resolved"
    assert result["holdout_sources"] == sorted(expected)
    assert result["uncertified_primary_holdouts"] == [primary[0]]
    assert len(result["fit_sources"]) == 8


def test_holdout_resolution_fails_closed_when_two_sources_are_not_certified():
    assignment = predeclare_source_holdouts(
        ["alpha", "beta", "gamma"], holdout_count=2,
        policy_id="holdout/1", selection_salt="frozen-v3",
    )
    result = resolve_source_holdouts(assignment, {
        "alpha": {"fit_eligible": True, "evaluation_eligible": True,
                  "holdout_eligible": True},
    })
    assert result["status"] == "blocked_insufficient_holdouts"


def test_holdout_resolution_rejects_tampered_priority():
    assignment = predeclare_source_holdouts(
        ["alpha", "beta", "gamma"], holdout_count=1,
        policy_id="holdout/1", selection_salt="frozen-v3",
    )
    assignment["holdout_priority"] = list(reversed(assignment["holdout_priority"]))
    try:
        resolve_source_holdouts(assignment, {})
    except ValueError as exc:
        assert "integrity" in str(exc)
    else:
        raise AssertionError("Tampered assignment must fail closed")


# MODIFIED: A reserve promoted to holdout must not leave fewer than six fit sources.
def test_holdout_fallback_blocks_when_fit_pool_is_too_small():
    assignment = predeclare_source_holdouts(
        [f"source-{index}" for index in range(8)], holdout_count=2,
        policy_id="holdout/1", selection_salt="frozen-v3",
    )
    priority = assignment["holdout_priority"]
    eligibility = {
        source: {"fit_eligible": True, "evaluation_eligible": True,
                 "holdout_eligible": source in priority[1:3]}
        for source in priority[:7]
    }
    result = resolve_source_holdouts(assignment, eligibility)
    assert result["holdout_sources"] == sorted(priority[1:3])
    assert len(result["fit_sources"]) == 5
    assert result["status"] == "blocked_insufficient_fit_sources"


# MODIFIED: A metric-only reserve cannot stand in for a labeled whole-source holdout.
def test_holdout_fallback_skips_fit_only_sources():
    assignment = predeclare_source_holdouts(
        [f"source-{index}" for index in range(10)], holdout_count=2,
        policy_id="holdout/1", selection_salt="frozen-v3",
    )
    priority = assignment["holdout_priority"]
    eligibility = {
        source: {"fit_eligible": True, "evaluation_eligible": index >= 3,
                 "holdout_eligible": index >= 3}
        for index, source in enumerate(priority)
    }
    result = resolve_source_holdouts(assignment, eligibility)
    assert result["holdout_sources"] == sorted(priority[3:5])
    assert result["status"] == "resolved"


# MODIFIED: Inventory evidence cannot become trainable without review and transform proof.
def test_source_certification_inventory_fails_closed():
    result = evaluate_source_certification({}, policy=SourceCertificationPolicy())
    assert not result["fit_eligible"]
    assert not result["evaluation_eligible"]
    assert not result["holdout_eligible"]
    assert "manual_semantic_review_missing" in result["fit_reason_codes"]
    assert "fault_label_mapping_unverified" in result["evaluation_reason_codes"]


# MODIFIED: Fit-only metric sources remain unavailable for recall and holdout evaluation.
def test_metric_only_source_can_be_fit_eligible_without_labels():
    evidence = {
        "manual_review_status": "accepted",
        "manual_review_evidence_hash": "a" * 64,
        "v2_transform_verified": True,
        "deterministic_transform_verified": True,
        "timestamp_mapping_verified": True,
        "entity_mapping_verified": True,
        "fault_label_mapping_verified": False,
        "accepted_healthy_rows": 1000,
        "accepted_healthy_evaluation_windows": 1000,
        "signal_families": ["resource_saturation"],
        "application_signal_families": ["resource_saturation"],
        "evaluation_families": [],
        "fault_episodes_by_family": {},
    }
    result = evaluate_source_certification(evidence, policy=SourceCertificationPolicy())
    assert result["fit_eligible"]
    assert not result["evaluation_eligible"]
    assert not result["holdout_eligible"]


# MODIFIED: Holdout admission uses frozen quantitative support, including application scope.
def test_holdout_eligibility_requires_frozen_episode_and_healthy_support():
    evidence = {
        "manual_review_status": "accepted",
        "manual_review_evidence_hash": "b" * 64,
        "v2_transform_verified": True,
        "deterministic_transform_verified": True,
        "timestamp_mapping_verified": True,
        "entity_mapping_verified": True,
        "fault_label_mapping_verified": True,
        "accepted_healthy_rows": 1000,
        "accepted_healthy_evaluation_windows": 500,
        "signal_families": ["errors", "latency"],
        "application_signal_families": ["errors", "latency"],
        "evaluation_families": ["errors", "latency"],
        "fault_episodes_by_family": {"errors": 5, "latency": 5},
    }
    result = evaluate_source_certification(evidence, policy=SourceCertificationPolicy())
    assert result["fit_eligible"]
    assert result["evaluation_eligible"]
    assert result["holdout_eligible"]


# MODIFIED: Log family is excluded until canonical entities overlap metric evidence.
def test_log_family_requires_metric_entity_alignment():
    policy = SourceCertificationPolicy()
    evidence = {
        "manual_review_status": "accepted",
        "manual_review_evidence_hash": "a" * 64,
        "v2_transform_verified": True,
        "deterministic_transform_verified": True,
        "timestamp_mapping_verified": True,
        "entity_mapping_verified": True,
        "accepted_healthy_rows": 100,
        "signal_families": ["logs"],
        "application_signal_families": ["logs"],
    }
    unaligned = evaluate_source_certification(evidence, policy=policy)
    assert not unaligned["fit_eligible"]
    assert not unaligned["log_family_certified"]

    events = [("source/default/cart", float(index)) for index in range(20)]
    windows = {"source/default/cart": [Window(0, 20)]}
    alignment = assess_log_metric_alignment(
        events, windows, minimum_match_ratio=policy.minimum_log_metric_match_ratio,
    )
    evidence["log_metric_alignment"] = alignment
    aligned = evaluate_source_certification(evidence, policy=policy)
    assert alignment["matched_log_events"] == 20
    assert aligned["fit_eligible"]
    assert aligned["effective_signal_families"] == ["logs"]


# MODIFIED: Temporal mismatch cannot be hidden by a matching service name.
def test_log_metric_alignment_rejects_missing_metric_time_support():
    events = [("source/default/cart", float(index)) for index in range(20)]
    result = assess_log_metric_alignment(
        events, {"source/default/cart": [Window(0, 18)]}, minimum_match_ratio=0.95,
    )
    assert result["matched_log_events"] == 18
    assert result["outside_metric_window_events"] == 2
    assert result["status"] == "blocked"


# MODIFIED: An altered alignment summary cannot certify the log family.
def test_log_alignment_rejects_tampered_evidence_hash():
    policy = SourceCertificationPolicy()
    evidence = {
        "manual_review_status": "accepted", "manual_review_evidence_hash": "a" * 64,
        "v2_transform_verified": True, "deterministic_transform_verified": True,
        "timestamp_mapping_verified": True, "entity_mapping_verified": True,
        "accepted_healthy_rows": 20, "signal_families": ["logs"],
        "application_signal_families": ["logs"],
    }
    alignment = assess_log_metric_alignment(
        [("source/default/cart", 1.0)],
        {"source/default/cart": [Window(0, 2)]},
        minimum_match_ratio=policy.minimum_log_metric_match_ratio,
    )
    alignment["total_log_events"] = 2
    evidence["log_metric_alignment"] = alignment
    assert not evaluate_source_certification(evidence, policy=policy)["log_family_certified"]
