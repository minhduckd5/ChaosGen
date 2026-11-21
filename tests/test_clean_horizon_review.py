"""Interval alternatives preserve gaps and apply existing purge without features."""
from scripts.review_clean_horizons import alternatives


# MODIFIED: Assert static bounds and conservative boundary exclusion remain separate.
def test_no_gap_stitching_and_no_duplicate_support():
    extraction = {"segments": [
        {"id": "a", "start": 0, "end": 600},
        {"id": "b", "start": 1800, "end": 2400},
        {"id": "c", "start": 3600, "end": 4200}],
        "split_options": [{"groups": {"train": {"segments": 1},
                                       "validation": {"segments": 1}},
                           "requested_ratios": [.6, .2, .2]}]}
    result = alternatives(extraction, 420)
    assert result["pre_split_candidate_slots"] == 9
    assert result["positive_support_segments"] == 3
    proposal = result["split_alternatives"][0]
    assert proposal["post_purge_candidate_slots"] <= 9
    assert proposal["final_quality_qualified_slots"] is None


def test_short_segments_do_not_borrow_history():
    extraction = {"segments": [{"id": "short", "start": 0, "end": 360}],
                  "split_options": []}
    assert alternatives(extraction, 420)["pre_split_candidate_slots"] == 0
