"""Metadata-only split tests with fabricated applications, runs and intervals."""

import pytest

from chaosgen.evaluation.corpus_contract import Window
from chaosgen.evaluation.public_split_contract import (
    AcquisitionAssignment, plan_target_history, validate_application_splits,
)


def test_entire_applications_are_held_out_across_dataset_names():
    records = (AcquisitionAssignment("online_boutique", "rcaeval", "a", "a" * 64, "source_train"),
               AcquisitionAssignment("online_boutique", "lab", "b", "b" * 64, "source_train"),
               AcquisitionAssignment("sock_shop", "rcaeval", "c", "c" * 64, "development"),
               AcquisitionAssignment("open5gs", "open5gs", "d", "d" * 64, "final_target"),
               AcquisitionAssignment("social_network", "eadro", "e", "e" * 64, "final_target"))
    result = validate_application_splits(records)
    assert result["held_out_applications"] == ["open5gs", "social_network", "train_ticket"]
    assert not result["trained"]


@pytest.mark.parametrize("application,role", [("social_network", "source_train"),
    ("open5gs", "development"), ("train_ticket", "source_train"), ("unrecognised", "source_train")])
def test_wrong_application_role_is_rejected(application, role):
    with pytest.raises(ValueError):
        validate_application_splits((AcquisitionAssignment(application, "source", "run", "a" * 64, role),))


def test_same_application_or_duplicate_acquisition_cannot_cross_roles():
    left = AcquisitionAssignment("train_ticket", "eadro", "run-a", "a" * 64, "source_train")
    for right in (AcquisitionAssignment("train_ticket", "rcaeval", "run-a", "b" * 64, "development"),
                  AcquisitionAssignment("sock_shop", "rcaeval", "run-b", "a" * 64, "development"),
                  AcquisitionAssignment("train_ticket", "rcaeval", "run-b", "b" * 64, "development")):
        with pytest.raises(ValueError):
            validate_application_splits((left, right))


def test_short_open5gs_history_is_unavailable_and_long_history_is_purged():
    short = plan_target_history(healthy=Window(0, 600), evaluation=Window(600, 1200),
                                verified_healthy=True, evidence="synthetic phases")
    assert short["calibration"]["status"] == short["local_fit"]["status"] == "UNAVAILABLE"
    long = plan_target_history(healthy=Window(0, 24000), evaluation=Window(24000, 26000),
                               verified_healthy=True, evidence="synthetic healthy witness")
    assert long["calibration"]["status"] == long["local_fit"]["status"] == "PLANNED"
    windows = long["local_fit"]["windows"]
    assert windows["threshold"]["start"] - windows["fit"]["end"] == 420
    assert windows["threshold"]["end"] <= 24000 - 420
    assert not long["fitting_performed"]


@pytest.mark.parametrize("healthy,verified,evidence", [(None, False, None),
    (Window(0, 24000), False, "fixture"), (Window(0, 24000), True, None),
    (Window(24000, 48000), True, "later healthy acquisition")])
def test_unverified_or_later_healthy_acquisition_is_not_used(healthy, verified, evidence):
    result = plan_target_history(healthy=healthy, evaluation=Window(12000, 18000),
                                 verified_healthy=verified, evidence=evidence)
    assert result["calibration"]["status"] == result["local_fit"]["status"] == "UNAVAILABLE"


def test_no_shortening_of_purge_to_make_small_history_eligible():
    with pytest.raises(ValueError):
        plan_target_history(healthy=Window(0, 24000), evaluation=Window(24000, 26000),
                             verified_healthy=True, evidence="fixture", dependency_horizon_seconds=60)


def test_train_ticket_all_dataset_copies_are_targets():
    records = tuple(AcquisitionAssignment("train_ticket", source, source, char * 64, "final_target")
                    for source, char in (("rcaeval", "a"), ("eadro", "b"), ("nezha", "c")))
    assert validate_application_splits(records)["assigned_acquisition_groups"] == 3


def test_separate_later_history_is_explicit_and_social_runs_never_concatenate():
    from chaosgen.evaluation.public_split_contract import HealthyAcquisition, plan_separate_acquisitions
    healthy = tuple(HealthyAcquisition(run, char * 64, Window(start, start + 1440), "fabricated witness")
                    for run, char, start in (("a", "a", 24000), ("b", "b", 36000)))
    kwargs = dict(application="social_network", healthy=healthy,
                  evaluation_run="fault", evaluation=Window(0, 1200), independence_verified=True)
    assert plan_separate_acquisitions(**kwargs)["local_fit"]["status"] == "UNAVAILABLE"
    result = plan_separate_acquisitions(**kwargs, mode="retrospective")
    assert result["local_fit"]["status"] == "PLANNED"
    assert result["local_fit"]["fit_run"] == "a"
    assert result["local_fit"]["threshold_run"] == "b"
    assert "not earlier history" in result["local_fit"]["chronology"]
    short = dict(kwargs, healthy=healthy[:1])
    assert plan_separate_acquisitions(**short, mode="retrospective")["local_fit"]["status"] == "UNAVAILABLE"
    with pytest.raises(ValueError):
        plan_separate_acquisitions(**dict(kwargs, healthy=(healthy[0], healthy[0])), mode="retrospective")


def test_train_ticket_separate_history_and_unverified_independence():
    from chaosgen.evaluation.public_split_contract import HealthyAcquisition, plan_separate_acquisitions
    kwargs = dict(application="train_ticket", healthy=(HealthyAcquisition("healthy", "a" * 64,
                  Window(24000, 32100), "synthetic witness"),), evaluation_run="fault",
                  evaluation=Window(0, 1200), independence_verified=True, mode="retrospective")
    planned = plan_separate_acquisitions(**kwargs)
    assert planned["local_fit"]["status"] == "PLANNED"
    assert planned["local_fit"]["windows"]["threshold"] == planned["calibration"]["windows"]["threshold"]
    assert plan_separate_acquisitions(**dict(kwargs, independence_verified=False))["local_fit"]["status"] == "UNAVAILABLE"
    assert plan_separate_acquisitions(**dict(kwargs, application="open5gs"))["calibration"]["status"] == "UNAVAILABLE"
