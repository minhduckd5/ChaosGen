from chaosgen.evaluation.corpus_contract import Window, reconcile_baseline, chronological_split


def test_empty_audit_does_not_certify_healthy_baseline():
    result = reconcile_baseline([Window(10, 20)], audit_coverage=[], mutation_windows=[],
                                healthy_windows=[Window(0, 100)], lookback_seconds=5, settling_seconds=5)
    assert not result["accepted"]
    assert result["quarantined"][0]["reasons"] == ["audit_coverage_unverified"]


def test_late_mutation_reconciles_and_duplicate_events_are_idempotent():
    args = dict(windows=[Window(10, 20), Window(40, 50)], audit_coverage=[Window(0, 100)],
                healthy_windows=[Window(0, 100)], lookback_seconds=5, settling_seconds=5)
    before = reconcile_baseline(**args, mutation_windows=[])
    after = reconcile_baseline(**args, mutation_windows=[Window(12, 15)])
    duplicate = reconcile_baseline(**args, mutation_windows=[Window(12, 15), Window(12, 15)])
    assert len(before["accepted"]) == 2
    assert len(after["accepted"]) == 1
    assert after == duplicate
    assert before["content_hash"] != after["content_hash"]


def test_crossing_episode_and_rolling_support_are_quarantined():
    result = chronological_split([Window(i, i + 5) for i in range(0, 300, 5)],
                                 train_end=100, validation_end=200,
                                 episodes=[Window(70, 130), Window(120, 160)], dependency_horizon=10)
    assert result["sufficient_support"]
    for bucket in ("train", "validation", "test"):
        for w in result[bucket]:
            assert not Window(w["start"] - 10, w["end"]).overlaps(Window(70, 160))
    assert max(w["end"] for w in result["train"]) < min(w["start"] - 10 for w in result["validation"])


def test_long_episode_reports_insufficient_holdout():
    result = chronological_split([Window(0, 40), Window(60, 90), Window(120, 150)],
                                 train_end=50, validation_end=100,
                                 episodes=[Window(1, 149)], dependency_horizon=10)
    assert not result["sufficient_support"]
