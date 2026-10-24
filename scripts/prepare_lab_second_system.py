"""Print the offline lab run schedule; never collect, fit, connect or inject."""

from __future__ import annotations

import argparse
import json
from collections import Counter


def build_plan():
    episodes = []
    targets = [
        ("recommendationservice", "k3s-worker1", "10.50.1.211"),
        ("productcatalogservice", "k3s-worker2", "10.50.1.212"),
        ("paymentservice", "k3s-worker1", "10.50.1.211"),
        ("shippingservice", "k3s-worker2", "10.50.1.212"),
    ]
    for service, node, address in targets:
        for kind in ("cpu", "memory"):
            onset = 420 + len(episodes) * 1200
            episodes.append({
                "episode": len(episodes) + 1,
                "service": service, "node": node, "worker_address": address,
                "fault": kind,
                "nominal_onset_seconds": onset,
                "nominal_fault_end_seconds": onset + 120,
                "required_calm_start_seconds": onset - 420,
                "primary_followup_end_seconds": onset + 300,
                "secondary_followup_end_seconds": onset + 900,
                "delay_if_not_recovered": True,
            })
    sessions = [
        {"session": i + 1, "drift_check_seconds": 1800,
         "scheduled_seconds_excluding_drift_check": 9720,
         "episodes": [{**e, "repeat": i + 1} for e in episodes]}
        for i in range(2)
    ]
    return {
        "schema": "lab-second-system-preparation/4",
        "execution_allowed": False,
        "status": "BLOCKED_LIVE_PREPARATION_ONLY",
        "recorded_environment_requires_pre_run_revalidation": {
            "application": "Online Boutique",
            "context": "default",
            "namespace": "default",
            "api": "https://10.50.1.210:6443",
            "inventory_checked_date": "2026-10-23",
            "prometheus": "http://10.50.1.220:9090",
            "metric_pack": "boutique_otel_app",
        },
        "calm_session": {
            "source_policy": "most_recent_qualifying_matched_time_windows_within7days_before_session_after17Oct",
            "learning_acquisition": {
                "warmup": [0, 420], "fit": [420, 2220],
                "purge": [2220, 2640], "calibration": [2640, 6240],
            },
            "healthy_evaluation_acquisition": {
                "warmup": [0, 420], "evaluate": [420, 7620],
            },
            "total_minimum_seconds": 13860,
            "alignment_and_recovery_padding_extra": True,
        },
        "fault_study": {
            "drift_check_not_used_for_refit_or_cutoff": True,
            "global_maximum_concurrent_faults": 1,
            "total_episodes": 16,
            "total_scheduled_seconds_excluding_drift_checks": 19440,
            "network_delay": "DEFERRED_PENDING_PER_TARGET_LATENCY_AND_SCOPED_CLEANUP",
            "sessions": sessions,
        },
        "recipe": {
            "detectors": ["pooled_isolation_forest", "pooled_median_iqr",
                          "per_service_median_iqr"],
            "calibration_row_exceedance_target": 0.02,
            "confirmation_valid_bins": 2, "bin_seconds": 60,
            "recall_windows_seconds": [300, 900],
            "retune_from_evaluation": False,
        },
        "blocking_requirements": [
            "explicit_operator_live_approval",
            "qualified_calm_intervals_and_source_support",
            "current_target_uid_cgroup_node_and_resource_caps",
            "lab_feature_contract_and_approved_collector_adapter",
            "calm_only_dose_check_and_frozen_exact_doses",
            "node_local_supervisor_cleanup_watchdog_and_owner_stop",
            "isolated_partition_and_cleanup_rehearsal",
            "immutable_exported_local_bundles_before_evaluation",
        ],
    }


def self_check():
    plan = build_plan()
    study = plan["fault_study"]
    sessions = study["sessions"]
    assert not plan["execution_allowed"]
    assert len(sessions) == 2
    assert study["global_maximum_concurrent_faults"] == 1
    for session in sessions:
        episodes = session["episodes"]
        assert Counter(e["fault"] for e in episodes) == {"cpu": 4, "memory": 4}
        assert Counter(e["node"] for e in episodes) == {"k3s-worker1": 4, "k3s-worker2": 4}
        assert len({(e["service"], e["fault"]) for e in episodes}) == len(episodes) == 8
        for previous, current in zip(episodes, episodes[1:]):
            assert current["nominal_onset_seconds"] - previous["nominal_onset_seconds"] == 1200
            assert previous["secondary_followup_end_seconds"] < current["nominal_onset_seconds"]
            assert previous["nominal_fault_end_seconds"] <= current["required_calm_start_seconds"]
        assert episodes[-1]["secondary_followup_end_seconds"] == 9720
    combinations = Counter((e['service'], e['fault']) for s in sessions for e in s['episodes'])
    assert len(combinations) == 8 and set(combinations.values()) == {2}
    assert sum(len(s["episodes"]) for s in sessions) == study["total_episodes"] == 16
    assert sum(s["scheduled_seconds_excluding_drift_check"] for s in sessions) == 19440
    calm = plan["calm_session"]
    assert calm["learning_acquisition"]["fit"][1] <= calm["learning_acquisition"]["calibration"][0] - 420
    assert 6240 + 7620 == calm["total_minimum_seconds"]
    assert build_plan() == plan
    return {"status": "PASS", "checks": "counts, timing, split isolation, determinism, live denial"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-check", action="store_true")
    args = parser.parse_args(argv)
    print(json.dumps(self_check() if args.self_check else build_plan(), indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
