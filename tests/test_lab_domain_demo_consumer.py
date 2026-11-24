"""Consumer, audit and retry cases use synthetic scorer callbacks only."""

import copy

import pytest

from chaosgen.evaluation import lab_domain_demo as d
from chaosgen.ingestion import lab_domain_bundle as b
from chaosgen.ingestion import lab_domain_runner as r
from tests.test_lab_domain_nar import nar_fixture, items_for, observed
from tests.test_lab_domain_runner import inputs


class Scorer:
    provenance = "synthetic_fixture"
    bindings = {"model_sha256": "a" * 64, "scaler_sha256": "b" * 64, "feature_policy_sha256": "c" * 64, "threshold_sha256": "d" * 64}
    threshold = 10.0

    def __init__(self, *, fail=False):
        self.calls = 0
        self.fail = fail

    def score(self, frame):
        self.calls += 1
        if self.fail:
            raise RuntimeError("DO-NOT-RETAIN")
        # Deliberately silent mock: alarm outcome must never affect acceptance.
        return [0.0] * len(frame)


def bundle(tmp_path, *, corrupt=False):
    docs, raw, _, _ = nar_fixture(tmp_path)
    registration = docs["registration"]
    before = observed(docs, raw, tmp_path / "bp", tmp_path / "bd", "before")
    after = observed(docs, raw, tmp_path / "ap", tmp_path / "ad", "after", previous=before)
    primary, backup = tmp_path / "capture-p", tmp_path / "capture-d"
    _, _, approval, _ = inputs(primary, backup)
    approval.update(registration_sha256=b.digest(registration), catalogue_sha256=b.digest(docs["catalogue"]))
    hashes = {"registration": b.digest(registration), "catalogue": b.digest(docs["catalogue"]), "approval": b.digest(approval)}
    items = items_for(registration)
    if corrupt:
        for item in items:
            if item["request"]["role"] == "count":
                item["response"]["data"]["result"][0]["values"][8][1] = "NaN"
    responses = {b.digest(item["request"]): item["response"] for item in items}
    ref = r.capture(registration, docs["catalogue"], approval, hashes, before["observation"], primary, backup,
                    observer_before=before, transport=lambda request: responses[b.digest(request)], now=lambda: registration["support_end"] + 20)
    manifest = r.seal(primary, backup, ref["sha256"], after["observation"], observer_after=after, now=lambda: registration["support_end"] + 40)
    return registration, primary, backup, manifest["sha256"]


def approval_for(registration, manifest_hash, primary, backup):
    return {"schema": "lab-domain-demo-score-approval/1", "provenance": "synthetic_fixture", "action": "demo_score_once", "owner_confirmed": True,
            "session_id": "fixture-session", "attempt": "A1", "registration_sha256": b.digest(registration), "manifest_sha256": manifest_hash,
            "amendment_sha256": "e" * 64, "criteria_sha256": "f" * 64, "operator_checklist_sha256": "1" * 64,
            "model_bindings": copy.deepcopy(Scorer.bindings), "threshold": Scorer.threshold, "code_sha256": d.closure(),
            "approved_at": registration["support_end"] + 40, "expires_at": registration["support_end"] + 1000,
            "output_roots": {"primary": str(primary.resolve()), "backup": str(backup.resolve())}, "retry_claim": None}


def run(tmp_path, *, corrupt=False, scorer=None, mutate=None):
    registration, source_p, source_d, manifest_hash = bundle(tmp_path, corrupt=corrupt)
    primary, backup = tmp_path / "score-p", tmp_path / "score-d"
    approval = approval_for(registration, manifest_hash, primary, backup)
    if mutate:
        mutate(approval)
    scorer = scorer or Scorer()
    options = dict(scorer=scorer, now=registration["support_end"] + 50)
    args = (source_p, source_d, manifest_hash, approval, b.digest(approval), primary, backup)
    result = d.score_once(*args, **options)
    return result, scorer, args, options


def test_one_score_silent_model_full_curve_gaps_and_immutable_mirrors(tmp_path):
    ref, scorer, args, options = run(tmp_path)
    result = b._mirror_reader(args[-2], args[-1])(ref)
    assert result["records"] and result["gaps"]
    assert all(record["score"] == 0 and record["alarm"] is False for record in result["records"])
    assert scorer.calls == 1 and result["scorer_dispatches"] == 1
    assert result["model_alarm_is_acceptance_criterion"] is False
    assert result["strict_scoring_permitted"] is result["fit_certified"] is False
    assert result["label"] == d.LABEL
    with pytest.raises(PermissionError, match="claimed"):
        d.score_once(*args, **options)
    assert scorer.calls == 1
    with pytest.raises(PermissionError, match="certified"):
        d.strict_score(*args)
    source_manifest = b._mirror_reader(args[0], args[1])({"name": "manifest.json", "sha256": args[2]})
    assert source_manifest["scoring_permitted"] is False


def test_invalid_data_classified_before_any_score_and_no_rerun_cause_inferred(tmp_path):
    ref, scorer, args, _ = run(tmp_path, corrupt=True)
    rejection = b._mirror_reader(args[-2], args[-1])(ref)
    assert scorer.calls == 0
    assert rejection["score_dispatched"] is False
    assert rejection["independent_failure_cause"] == "not_established"
    assert not (args[-2] / "score-claim.json").exists()


@pytest.mark.parametrize("mutate", [
    lambda a: a.update(owner_confirmed=False), lambda a: a.update(expires_at=0),
    lambda a: a.update(provenance="direct_owner"), lambda a: a.update(manifest_sha256="0" * 64),
    lambda a: a["model_bindings"].update(model_sha256="0" * 64), lambda a: a.update(threshold=20),
    lambda a: a.update(code_sha256={}), lambda a: a.update(attempt="A2"),
])
def test_unapproved_unpinned_expired_or_unregistered_a2_never_scores(tmp_path, mutate):
    scorer = Scorer()
    with pytest.raises((ValueError, PermissionError, TypeError)):
        run(tmp_path, scorer=scorer, mutate=mutate)
    assert scorer.calls == 0
    assert not (tmp_path / "score-p/score-claim.json").exists()


def test_callback_crash_burns_claim_no_echo_or_rescore(tmp_path):
    scorer = Scorer(fail=True)
    with pytest.raises(RuntimeError):
        run(tmp_path, scorer=scorer)
    assert scorer.calls == 1
    assert b"DO-NOT-RETAIN" not in (tmp_path / "score-p/score-uncertain.json").read_bytes()
    assert (tmp_path / "score-d/score-claim.json").exists()


def retry_decision(rejection_hash):
    return {"schema": "lab-domain-demo-retry-decision/1", "provenance": "synthetic_fixture", "owner_confirmed": True,
            "preregistered_policy_sha256": "e" * 64, "attempt": "A2", "first_rejection_sha256": rejection_hash,
            "independent_of_fault_effect": True, "failure_cause_review_sha256": "f" * 64,
            "scores_seen": False, "previous_retry_count": 0}


def test_single_retry_claim_requires_independent_review_and_cleanup(tmp_path):
    ref, _, args, _ = run(tmp_path, corrupt=True)
    decision = retry_decision(ref["sha256"])
    result = d.claim_retry(args[-2], args[-1], decision, ref["sha256"], cleanup_verified=True, recovery_verified=True)
    assert result["attempt"] == "A2" and result["must_disclose_A1"] is True
    assert result["capture_authorized"] is result["fault_authorized"] is False
    with pytest.raises(PermissionError, match="already claimed"):
        d.claim_retry(args[-2], args[-1], decision, ref["sha256"], cleanup_verified=True, recovery_verified=True)


def test_a2_frozen_new_window_single_consumption_even_when_invalid(tmp_path, monkeypatch):
    ref, _, first_args, _ = run(tmp_path / "a1", corrupt=True)
    d.claim_retry(first_args[-2], first_args[-1], retry_decision(ref["sha256"]),
                  ref["sha256"], cleanup_verified=True, recovery_verified=True)
    retry_ref = {"primary": str(first_args[-2]), "backup": str(first_args[-1]),
                 "sha256": b.file_digest(first_args[-2] / "retry-claim.json")}
    registration, _, verdict, _ = d.inspect_quality(*first_args[:3])
    old_end = registration["support_end"]
    registration["support_start"] = old_end + 60
    registration["support_end"] = old_end + 3600
    manifest_hash = "2" * 64
    primary, backup = tmp_path / "a2-p", tmp_path / "a2-d"
    approval = approval_for(registration, manifest_hash, primary, backup)
    approval.update(attempt="A2", retry_claim=retry_ref)
    scorer = Scorer()
    now = registration["support_end"] + 50
    d.admit(approval, b.digest(approval), registration, manifest_hash, primary, backup, scorer, now=now)
    drift = copy.deepcopy(registration)
    drift["source_contract"]["quality_policy"]["maximum_source_age_seconds"] += 1
    changed = copy.deepcopy(approval)
    changed["registration_sha256"] = b.digest(drift)
    with pytest.raises(PermissionError, match="frozen source"):
        d.admit(changed, b.digest(changed), drift, manifest_hash, primary, backup, scorer, now=now)
    # Inject an already-classified synthetic bundle to isolate attempt admission
    # from the capture/seal integration exercised separately in NAR tests.
    monkeypatch.setattr(d, "inspect_quality", lambda *args: (registration, None, verdict, False))
    d.score_once(*first_args[:2], manifest_hash, approval, b.digest(approval), primary, backup, scorer=scorer, now=now)
    assert scorer.calls == 0
    assert (first_args[-1] / "retry-consumed.json").exists()
    other_p, other_d = tmp_path / "other-p", tmp_path / "other-d"
    approval["output_roots"] = {"primary": str(other_p.resolve()), "backup": str(other_d.resolve())}
    with pytest.raises(PermissionError, match="already consumed"):
        d.score_once(*first_args[:2], manifest_hash, approval, b.digest(approval), other_p, other_d, scorer=scorer, now=now)


@pytest.mark.parametrize("change,cleanup,recovery,claimed", [
    (lambda x: x.update(independent_of_fault_effect=False), True, True, False),
    (lambda x: x.update(scores_seen=True), True, True, False),
    (lambda x: x.update(previous_retry_count=1), True, True, False),
    (lambda x: x.update(attempt="A3"), True, True, False),
    (lambda x: None, False, True, False), (lambda x: None, True, False, False),
    (lambda x: None, True, True, True),
])
def test_retry_denied_after_score_or_ambiguous_cause_or_unsafe_cleanup(tmp_path, change, cleanup, recovery, claimed):
    ref, _, args, _ = run(tmp_path, corrupt=True)
    rejection = b._mirror_reader(args[-2], args[-1])(ref)
    decision = retry_decision(ref["sha256"])
    change(decision)
    with pytest.raises(PermissionError, match="gate denied"):
        d.admit_retry(decision, first_rejection=rejection, first_rejection_hash=ref["sha256"], score_claimed=claimed,
                      cleanup_verified=cleanup, recovery_verified=recovery)
