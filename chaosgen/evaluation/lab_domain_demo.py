"""Isolated synthetic DEMO-ONLY consumer and audited attempt controller.

The strict bundle stays captured_not_certified/scoring_permitted=false. This
revision permits frozen arithmetic on fabricated model artifacts only. It has
no real artifact loader, live capture, signature verifier, LLM or fault capability.
"""

from __future__ import annotations

import math
from pathlib import Path

from chaosgen.ingestion import lab_domain_bundle as b
from chaosgen.ingestion import lab_domain_contract as c
from chaosgen.ingestion import lab_domain_observer as o
from chaosgen.ingestion import lab_domain_runner as r
from chaosgen.ingestion import lab_domain_source as s
from chaosgen.ml import lab_domain_quality as q
from chaosgen.ml.lab_domain_window import build_features
from chaosgen.storage.atomic_io import ExclusiveFileLock

ROOT = Path(__file__).resolve().parents[2]
CODE = (
    "chaosgen/evaluation/lab_domain_demo.py", "chaosgen/ml/lab_domain_quality.py",
    "chaosgen/ml/lab_domain_window.py", "chaosgen/ml/lab_domain_transform.py",
    "chaosgen/ingestion/lab_domain_bundle.py", "chaosgen/ingestion/lab_domain_contract.py",
    "chaosgen/ingestion/lab_domain_observer.py", "chaosgen/ingestion/lab_domain_runner.py",
    "chaosgen/ingestion/lab_domain_source.py", "chaosgen/storage/atomic_io.py",
    "chaosgen/ml/entity_corpus_features.py",
    "chaosgen/ml/lab_domain_frozen_demo.py", "chaosgen/ml/lab_domain_backend.py",
)
LABEL = "DEMO-ONLY / synthetic fixture / captured_not_certified"


def closure():
    return {name: b.file_digest(ROOT / name) for name in CODE}


def admit(approval, expected_hash, registration, manifest_hash, primary, backup, scorer, *, now):
    fields = {"schema", "provenance", "action", "owner_confirmed", "session_id", "attempt",
                        "registration_sha256", "manifest_sha256", "amendment_sha256", "criteria_sha256",
                        "operator_checklist_sha256", "model_bindings", "threshold", "code_sha256",
                        "approved_at", "expires_at", "output_roots", "retry_claim"}
    frozen = approval.get("schema") == "lab-domain-demo-score-approval/2"
    if frozen:
        fields.add("candidate_manifest_sha256")
    o.closed(approval, fields)
    if b.digest(approval) != s.sha256(expected_hash):
        raise ValueError("Demo approval immutable hash mismatch")
    if registration["context"] != "fixture" or approval["provenance"] != "synthetic_fixture" or getattr(scorer, "provenance", None) != "synthetic_fixture":
        raise PermissionError("Only synthetic scorer adapters are implemented")
    if approval["schema"] not in {"lab-domain-demo-score-approval/1", "lab-domain-demo-score-approval/2"} or approval["action"] != "demo_score_once" or approval["owner_confirmed"] is not True or approval["attempt"] not in {"A1", "A2"}:
        raise PermissionError("Direct synthetic DEMO-ONLY approval required")
    s.bounded_name(approval["session_id"])
    for key in ("amendment_sha256", "criteria_sha256", "operator_checklist_sha256"):
        s.sha256(approval[key])
    if approval["registration_sha256"] != b.digest(registration) or approval["manifest_sha256"] != manifest_hash or approval["code_sha256"] != closure():
        raise ValueError("Demo immutable input/code binding mismatch")
    o.closed(approval["model_bindings"], {"model_sha256", "scaler_sha256", "feature_policy_sha256", "threshold_sha256"})
    for value in approval["model_bindings"].values():
        s.sha256(value)
    if getattr(scorer, "bindings", None) != approval["model_bindings"] or getattr(scorer, "threshold", None) != approval["threshold"]:
        raise ValueError("Frozen synthetic model/threshold binding mismatch")
    if frozen:
        from chaosgen.ml.lab_domain_frozen_demo import FrozenFixtureScorer
        if not isinstance(scorer, FrozenFixtureScorer) or s.sha256(approval["candidate_manifest_sha256"]) != scorer.candidate_sha256:
            raise PermissionError("Pinned frozen fixture scorer required")
        if not isinstance(approval["threshold"], dict) or not 1 <= len(approval["threshold"]) <= 3:
            raise ValueError("Explicit frozen group thresholds required")
        for value in approval["threshold"].values():
            s.timestamp(value)
    else:
        s.timestamp(approval["threshold"])
    approved, expires = s.timestamp(approval["approved_at"]), s.timestamp(approval["expires_at"])
    if not approved <= s.timestamp(now) <= expires:
        raise PermissionError("Expired or premature demo approval")
    roots = b.validate_roots(registration, primary, backup)
    if approval["output_roots"] != {"primary": str(roots[0]), "backup": str(roots[1])}:
        raise ValueError("Demo mirror roots differ from approval")
    if approval["attempt"] == "A1":
        if approval["retry_claim"] is not None:
            raise ValueError("Unexpected retry claim for A1")
    else:
        ref = o.closed(approval["retry_claim"], {"primary", "backup", "sha256"})
        retry = r._read_mirror(b.safe_folder(ref["primary"]), b.safe_folder(ref["backup"]),
                               {"name": "retry-claim.json", "sha256": s.sha256(ref["sha256"])})
        if (retry["schema"] != "lab-domain-demo-retry-claim/1" or retry["session_id"] != approval["session_id"]
                or retry["model_bindings"] != approval["model_bindings"] or retry["threshold"] != approval["threshold"]
                or retry["identity_sha256"] != b.digest(registration["source_proof"])):
            raise PermissionError("A2 retry/frozen binding mismatch")
        if (retry["source_contract_sha256"] != b.digest(registration["source_contract"])
                or retry["first_manifest_sha256"] == manifest_hash
                or registration["support_start"] <= retry["first_support_end"]):
            raise PermissionError("A2 requires a new nonoverlapping window with frozen source policy")
        if frozen and retry.get("candidate_manifest_sha256") != approval["candidate_manifest_sha256"]:
            raise PermissionError("A2 frozen candidate manifest differs from A1")
    return roots


def strict_score(*args, **kwargs):
    """The isolated demo must never grant strict scoring permission."""
    raise PermissionError("Strict scoring requires certified evidence; demo approval is insufficient")


def inspect_quality(primary, backup, manifest_hash):
    registration, items = b.load_bundle(primary, backup, manifest_hash)
    if registration.get("source_contract") is None:
        raise PermissionError("Shared NAR typed source contract required")
    read = b._mirror_reader(b.safe_folder(primary), b.safe_folder(backup))
    manifest = read({"name": "manifest.json", "sha256": manifest_hash})
    before, after = read(manifest["typed_observer_before"]), read(manifest["typed_observer_after"])
    typed = c.validate_pair(registration, before["observation"], after["observation"], before, after,
                            now=after["observation"]["captured_at"])
    verdict = q.evaluate(registration, items)
    if not verdict["data_valid"]:
        return registration, None, verdict, False
    frame, _ = build_features(registration, items, typed_evidence=typed)
    qualified = q.qualify_features(frame, verdict)
    return registration, qualified, verdict, True


def score_once(source_primary, source_backup, manifest_hash, approval, approval_hash, primary, backup, *, scorer, now):
    # All data validation completes before any score dispatch. No model outcome
    # participates in data acceptance, and no invalid reason authorizes a rerun.
    registration, frame, verdict, valid_data = inspect_quality(source_primary, source_backup, manifest_hash)
    primary, backup = admit(approval, approval_hash, registration, manifest_hash, primary, backup, scorer, now=now)
    primary.mkdir(parents=True, exist_ok=True)
    with ExclusiveFileLock(primary / "demo-score.lock", timeout=0):
        if (primary / "score-claim.json").exists() or (backup / "score-claim.json").exists() or (primary / "quality-rejection.json").exists() or (backup / "quality-rejection.json").exists():
            raise PermissionError("Demo attempt already claimed or rejected; no rescore")
        if approval["attempt"] == "A2":
            ref = approval["retry_claim"]
            retry_primary, retry_backup = b.validate_roots(
                {"context": "fixture"}, ref["primary"], ref["backup"])
            with ExclusiveFileLock(retry_primary / "demo-retry-consume.lock", timeout=0):
                if any((root / "retry-consumed.json").exists() for root in (retry_primary, retry_backup)):
                    raise PermissionError("A2 already consumed, including invalid or uncertain attempts")
                b.mirrored_write(retry_primary, retry_backup, "retry-consumed.json",
                                 {"schema": "lab-domain-demo-retry-consumed/1",
                                  "approval_sha256": approval_hash, "manifest_sha256": manifest_hash})
        quality_ref = b.mirrored_write(primary, backup, "quality-verdict.json", verdict)
        if not valid_data:
            rejection = {"schema": "lab-domain-demo-quality-rejection/1", "label": LABEL,
                         "approval_sha256": approval_hash, "manifest_sha256": manifest_hash,
                         "session_id": approval["session_id"], "attempt": approval["attempt"],
                         "model_bindings": approval["model_bindings"], "threshold": approval["threshold"],
                         "identity_sha256": b.digest(registration["source_proof"]),
                         "source_contract_sha256": b.digest(registration["source_contract"]),
                         "support_end": registration["support_end"],
                         "quality": quality_ref, "score_dispatched": False,
                         "independent_failure_cause": "not_established"}
            if approval["schema"] == "lab-domain-demo-score-approval/2":
                rejection["candidate_manifest_sha256"] = approval["candidate_manifest_sha256"]
            return b.mirrored_write(primary, backup, "quality-rejection.json", rejection)
        claim = {"schema": "lab-domain-demo-score-claim/1", "label": LABEL, "approval_sha256": approval_hash,
                 "session_id": approval["session_id"], "attempt": approval["attempt"], "manifest_sha256": manifest_hash,
                 "quality": quality_ref, "claimed_at": now, "model_bindings": approval["model_bindings"]}
        if approval["schema"] == "lab-domain-demo-score-approval/2":
            claim["candidate_manifest_sha256"] = approval["candidate_manifest_sha256"]
        b.mirrored_write(primary, backup, "score-claim.json", claim)
    try:
        eligible = frame.loc[frame["data_quality_eligible"]].copy()
        records = []
        model_gaps = []
        dispatched = False
        if not eligible.empty:
            dispatched = True
            if approval["schema"] == "lab-domain-demo-score-approval/2":
                rows = scorer.score_records(eligible.copy())
                if len(rows) != len(eligible):
                    raise ValueError("Frozen scorer must preserve every row")
                for (_, row), scored in zip(eligible.iterrows(), rows):
                    if any(scored[key] != row[key] for key in ("entity", "entity_uid", "segment_id", "timestamp")) or scored["threshold"] != approval["threshold"].get(scored["group"]):
                        raise ValueError("Frozen score identity/threshold mismatch")
                    base = {"timestamp": float(row["timestamp"]), "entity_key": row["entity_key"],
                            "entity_uid": row["entity_uid"], "segment_id": row["segment_id"],
                            "group": scored["group"], "threshold": scored["threshold"], "label": LABEL}
                    value = scored["score"]
                    if scored["status"] == "UNKNOWN" and value is None:
                        model_gaps.append({**base, "status": "UNKNOWN", "reasons": [scored["reason"]]})
                    elif type(value) in (int, float) and math.isfinite(value) and scored["status"] == ("positive" if value > scored["threshold"] else "negative"):
                        records.append({**base, "score": float(value), "alarm": value > scored["threshold"]})
                    else:
                        raise ValueError("Finite frozen score or explicit abstention required")
            else:
                scores = scorer.score(eligible.copy())
                if len(scores) != len(eligible) or any(type(value) not in (int, float) or not math.isfinite(value) for value in scores):
                    raise ValueError("Complete finite synthetic scores required")
                for (_, row), value in zip(eligible.iterrows(), scores):
                    records.append({"timestamp": float(row["timestamp"]), "entity_key": row["entity_key"],
                                    "score": float(value), "threshold": approval["threshold"],
                                    "alarm": value > approval["threshold"], "label": LABEL})
        gaps = [{"timestamp": float(row["timestamp"]), "entity_key": row["entity_key"], "status": "UNKNOWN",
                 "reasons": row["data_quality_reasons"] or ["retained_features_unqualified"]}
                for _, row in frame.loc[~frame["data_quality_eligible"]].iterrows()] + model_gaps
        result = {"schema": "lab-domain-demo-score-result/1", "label": LABEL,
                  "status": "scored_demo_only" if records else "inconclusive_no_eligible_bins",
                  "manifest_sha256": manifest_hash, "approval_sha256": approval_hash, "session_id": approval["session_id"],
                  "attempt": approval["attempt"], "quality": quality_ref, "model_bindings": approval["model_bindings"],
                  "records": records, "gaps": gaps, "scorer_dispatches": int(dispatched),
                  "strict_scoring_permitted": False, "fit_certified": False,
                  "model_alarm_is_acceptance_criterion": False, "residual_limitation": q.RESIDUAL_LIMITATION}
        if approval["schema"] == "lab-domain-demo-score-approval/2":
            result["candidate_manifest_sha256"] = approval["candidate_manifest_sha256"]
        return b.mirrored_write(primary, backup, "score-result.json", result)
    except Exception as exc:
        b.mirrored_write(primary, backup, "score-uncertain.json", {"schema": "lab-domain-demo-score-uncertain/1",
                         "label": LABEL, "approval_sha256": approval_hash, "error_type": type(exc).__name__,
                         "rescore_allowed": False})
        raise


def admit_retry(decision, *, first_rejection, first_rejection_hash, score_claimed, cleanup_verified, recovery_verified):
    """Pure fixture controller: max A1+A2, independent invalidity before scores.

    Real operator authentication, stop verification and scheduler are absent.
    This function does not perform capture, injection or automatic retry.
    """
    o.closed(decision, {"schema", "provenance", "owner_confirmed", "preregistered_policy_sha256", "attempt",
                        "first_rejection_sha256", "independent_of_fault_effect", "failure_cause_review_sha256",
                        "scores_seen", "previous_retry_count"})
    if decision["schema"] != "lab-domain-demo-retry-decision/1" or decision["provenance"] != "synthetic_fixture" or decision["owner_confirmed"] is not True:
        raise PermissionError("Direct synthetic retry review required")
    for key in ("preregistered_policy_sha256", "failure_cause_review_sha256"):
        s.sha256(decision[key])
    if b.digest(first_rejection) != first_rejection_hash or decision["first_rejection_sha256"] != first_rejection_hash or first_rejection.get("schema") != "lab-domain-demo-quality-rejection/1" or first_rejection.get("score_dispatched") is not False or first_rejection.get("attempt") != "A1":
        raise PermissionError("A1 independently reviewed quality rejection required")
    if (decision["attempt"] != "A2" or type(decision["previous_retry_count"]) is not int or decision["previous_retry_count"] != 0
            or decision["independent_of_fault_effect"] is not True or decision["scores_seen"] is not False
            or score_claimed is not False or cleanup_verified is not True or recovery_verified is not True):
        raise PermissionError("Retry budget/cause/score/cleanup/recovery gate denied")
    return {"attempt": "A2", "maximum_total_attempts": 2, "capture_authorized": False,
            "fault_authorized": False, "decision_sha256": b.digest(decision), "must_disclose_A1": True}


def claim_retry(primary, backup, decision, rejection_hash, *, cleanup_verified, recovery_verified):
    """Persist a single fixture retry decision; never dispatch a retry itself."""
    primary, backup = b.validate_roots({"context": "fixture"}, primary, backup)
    rejection = b._mirror_reader(primary, backup)({"name": "quality-rejection.json", "sha256": rejection_hash})
    result = admit_retry(decision, first_rejection=rejection, first_rejection_hash=rejection_hash,
                         score_claimed=any((root / "score-claim.json").exists() for root in (primary, backup)),
                         cleanup_verified=cleanup_verified, recovery_verified=recovery_verified)
    with ExclusiveFileLock(primary / "demo-score.lock", timeout=0):
        if any((root / "retry-claim.json").exists() for root in (primary, backup)):
            raise PermissionError("A2 decision already claimed; no additional retry")
        claim = {"schema": "lab-domain-demo-retry-claim/1",
                         "label": LABEL, "session_id": rejection["session_id"], "first_rejection_sha256": rejection_hash,
                         "model_bindings": rejection["model_bindings"], "threshold": rejection["threshold"],
                         "identity_sha256": rejection["identity_sha256"],
                         "source_contract_sha256": rejection["source_contract_sha256"],
                         "first_manifest_sha256": rejection["manifest_sha256"],
                         "first_support_end": rejection["support_end"],
                         "decision": decision, "result": result}
        if "candidate_manifest_sha256" in rejection:
            claim["candidate_manifest_sha256"] = rejection["candidate_manifest_sha256"]
        b.mirrored_write(primary, backup, "retry-claim.json", claim)
    return result
