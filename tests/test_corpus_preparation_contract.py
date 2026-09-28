from chaosgen.evaluation.corpus_contract import (
    CorpusBoundaryPolicy,
    Window,
    chronological_split,
    predeclare_source_holdouts,
    reconcile_baseline,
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
        ["alpha", "beta", "gamma", "delta"], holdout_count=2,
        policy_id="holdout/1", selection_salt="frozen-v3",
    )
    primary = assignment["holdout_priority"][:2]
    certified = [source for source in assignment["holdout_priority"] if source != primary[0]]
    result = resolve_source_holdouts(assignment, certified)
    expected = [source for source in assignment["holdout_priority"] if source in certified][:2]
    assert result["status"] == "resolved"
    assert result["holdout_sources"] == sorted(expected)
    assert result["uncertified_primary_holdouts"] == [primary[0]]


def test_holdout_resolution_fails_closed_when_two_sources_are_not_certified():
    assignment = predeclare_source_holdouts(
        ["alpha", "beta", "gamma"], holdout_count=2,
        policy_id="holdout/1", selection_salt="frozen-v3",
    )
    result = resolve_source_holdouts(assignment, ["alpha"])
    assert result["status"] == "blocked_insufficient_holdouts"


def test_holdout_resolution_rejects_tampered_priority():
    assignment = predeclare_source_holdouts(
        ["alpha", "beta", "gamma"], holdout_count=1,
        policy_id="holdout/1", selection_salt="frozen-v3",
    )
    assignment["holdout_priority"] = list(reversed(assignment["holdout_priority"]))
    try:
        resolve_source_holdouts(assignment, ["alpha", "beta"])
    except ValueError as exc:
        assert "integrity" in str(exc)
    else:
        raise AssertionError("Tampered assignment must fail closed")
