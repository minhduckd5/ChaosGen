"""Idempotent Prepare/Reconcile completion bridge into the scenario compiler."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from chaosgen.advisor.compiler import RunnableScenarioCompiler
from chaosgen.advisor.report_store import load_report, save_report
from chaosgen.advisor.scenario_generator import ScenarioGenerator
from chaosgen.config.paths import CONFIG_DIR, ensure_config_dir
from chaosgen.schemas.incidents import IncidentVerdict
from chaosgen.schemas.scenarios import CompileStatus

COMPLETION_STORE = CONFIG_DIR / "setup_compile_completions.json"


def _load_completions(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_completions(path: Path, data: dict[str, Any]) -> None:
    ensure_config_dir()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, indent=2), encoding="utf-8")
    temporary.replace(path)


def recompile_after_setup(
    *,
    record: Any,
    settings: Any,
    event_kind: str = "prepare",
    completion_store: Path = COMPLETION_STORE,
) -> dict[str, Any]:
    """Compile each matching setup requirement once for this verified session result."""

    try:
        report = load_report()
    except FileNotFoundError:
        return {"triggered": False, "reason": "no_advisor_report", "ready": 0}

    pending = {
        result.candidate_id: result
        for result in report.compile_results
        if result.status
        in (CompileStatus.REQUIRES_SETUP, CompileStatus.SETUP_VERIFICATION_FAILED)
    }
    hypotheses = {
        hypothesis.source_cluster_id: hypothesis
        for hypothesis in report.candidate_hypotheses
        if hypothesis.source_cluster_id in pending
    }
    if not hypotheses:
        return {"triggered": False, "reason": "no_matching_setup_requirement", "ready": 0}

    if getattr(record, "state", None) != "ready":
        failure_reason = str(
            getattr(record, "error", None)
            or f"setup completion state={getattr(record, 'state', None)!r}"
        )
        replacements = {}
        for candidate_id, result in pending.items():
            replacements[candidate_id] = result.model_copy(
                update={
                    "status": CompileStatus.SETUP_VERIFICATION_FAILED,
                    "reason": failure_reason,
                }
            )
        report.compile_results = [
            replacements.get(result.candidate_id, result)
            for result in report.compile_results
        ]
        save_report(report)
        return {
            "triggered": True,
            "reason": "setup_verification_failed",
            "ready": 0,
            "processed": len(replacements),
        }

    registry = _load_completions(completion_store)
    session_id = str(getattr(record, "session_id", None) or "")
    fingerprint = str(getattr(record, "fingerprint_key", None) or "")
    compiler = RunnableScenarioCompiler(
        settings=settings,
        generator=ScenarioGenerator(
            confidence_threshold=settings.advisor.confidence_threshold
        ),
    )
    new_results = []
    new_experiments = []
    new_hypotheses = []
    processed_keys: list[str] = []

    for candidate_id, hypothesis in hypotheses.items():
        requirement = pending[candidate_id]
        key = "|".join(
            [
                requirement.setup_requirement_id or f"candidate-{candidate_id}",
                session_id,
                fingerprint,
                event_kind,
            ]
        )
        if key in registry:
            continue
        result, experiment = compiler.compile_one(hypothesis)
        if (
            result.status == CompileStatus.REQUIRES_SETUP
            and result.setup_requirement_id == requirement.setup_requirement_id
        ):
            result = result.model_copy(
                update={
                    "status": CompileStatus.SETUP_VERIFICATION_FAILED,
                    "reason": (
                        "Prepared requirement did not pass post-setup verification: "
                        + result.reason
                    ),
                }
            )
            experiment = None
        new_results.append(result)
        if result.status == CompileStatus.READY and experiment is not None:
            new_experiments.append(experiment)
            new_hypotheses.append(hypothesis)
        registry[key] = {
            "candidate_id": candidate_id,
            "status": result.status.value,
            "scenario_name": result.scenario_name,
        }
        processed_keys.append(key)

    if not processed_keys:
        return {"triggered": False, "reason": "duplicate_completion", "ready": 0}

    replacements = {result.candidate_id: result for result in new_results}
    report.compile_results = [
        replacements.get(result.candidate_id, result) for result in report.compile_results
    ]
    report.generated_experiments.extend(new_experiments)
    report.hypotheses.extend(new_hypotheses)
    ready_ids = {hypothesis.source_cluster_id for hypothesis in new_hypotheses}
    report.incident_candidates = [
        candidate.model_copy(
            update={
                "verdict": (
                    IncidentVerdict.CHRONIC
                    if (candidate.metadata or {}).get("provisional_chronic")
                    else IncidentVerdict.REAL
                )
            }
        )
        if candidate.cluster_id in ready_ids
        else candidate
        for candidate in report.incident_candidates
    ]
    for experiment in new_experiments:
        sci = ScenarioGenerator.compute_sci(experiment)
        sci.compute()
        report.sci_scores.append(sci)

    save_report(report)
    _save_completions(completion_store, registry)
    return {
        "triggered": True,
        "reason": "completion_processed",
        "ready": len(new_experiments),
        "processed": len(processed_keys),
        "report": report,
    }
