"""Catalog as a knowledge base: Mark KNOWN, Add to Catalog from a finished run, and each entry's run history.

An entry (template or batch) saved before any run is DESCRIBED. Only a run that gave an answer (PASS or FAIL)
makes one KNOWN, and only when an operator confirms it:
- Mark KNOWN: the run was filled from a Catalog entry and still holds its experiment; that entry, and the template a
  batch was filled from, get the knowledge record (signature, run result, origin).
- Add to Catalog: any answered run is saved as a new KNOWN template, its targets turned into slots so it can run on
  another profile; the run result keeps where it ran.
The run history of an entry lists every run filled from it, rebuilt from the saved verdicts on each read; it is never
stored and never scored. Nothing here queues or injects.
"""
from __future__ import annotations

from typing import Annotated, Any, Literal, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from chaosgen.api.deps import GatewaySecretDep, MutatingLockDep, OperatorDep

router = APIRouter(prefix="/v1", tags=["catalog"])


class FromRunRequest(BaseModel):
    model_config = {"extra": "forbid"}
    environment: Literal["kubernetes", "host"]
    # a Kubernetes batch run: its 12-character queue_id; a Bare Metal scenario run: its 16-character run_id
    run_id: str = Field(pattern=r"^[0-9a-f]{12}$|^[0-9a-f]{16}$")
    name: Optional[str] = Field(None, min_length=1, max_length=60)   # None: the run's own batch name
    description: Optional[str] = Field(None, max_length=300)
    architecture: Optional[str] = Field(None, max_length=40)
    tags: list[Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,30}$")]] = Field(default_factory=list, max_length=12)
    hypothesis: Optional[str] = Field(None, max_length=300)
    residual_risk: Optional[str] = Field(None, max_length=500)
    separate: bool = False   # the operator saw the Catalog's twin of this experiment and keeps this as its own entry


def require_reason(outcome: str, resilience: dict[str, Any], residual_risk: Optional[str]) -> None:
    """422 when the checks and what users felt disagree and no residual risk was written."""
    from chaosgen.evaluation import catalog_knowledge as ck

    if ck.needs_reason(outcome, resilience.get("class")) and not (residual_risk or "").strip():
        why = f"every check passed but users were affected ({resilience.get('class')})"
        raise HTTPException(422, f"This run ended {outcome.upper()}: {why}. Write the residual risk you accept before "
                                 "it becomes KNOWN.")


def _host_folder():
    from chaosgen.config.paths import CONFIG_DIR

    return CONFIG_DIR / "host_fault_receipts"


def _proposal(**match: Any) -> Optional[dict[str, Any]]:
    from chaosgen.storage import host_proposals

    return next((r for r in host_proposals.load() if all(r.get(k) == v for k, v in match.items())), None)


def _edited(proposal: Optional[dict[str, Any]], content_id: Optional[str]) -> bool:
    """The run's own proposal, changed in the Run builder before it ran: what ran is not what was generated."""
    return proposal is not None and (proposal.get("scenario") or {}).get("content_id") != content_id


def _incident_of(proposal: Optional[dict[str, Any]], source: Optional[str]) -> Optional[dict[str, Any]]:
    """The proposal whose anomalies the run answers: its own, or, for a run filled from a Catalog entry, the proposal
    that entry was saved from. None for an experiment built by hand (its signature then records no signals)."""
    if proposal is not None or not source:
        return proposal
    from chaosgen.storage import host_proposals

    return next((r for r in host_proposals.load() if r.get("state") in ("templated", "batched")
                 and source in (r.get("template"), r.get("batch"))), None)


def _signature(environment: str, architecture: str, incident: Optional[dict[str, Any]], units: list[str]):
    from chaosgen.evaluation import catalog_knowledge as ck

    return ck.signature(environment, architecture, ck.incident_anomalies(incident), units,
                        explained=(incident or {}).get("anomalies") or [])


def _profile_of(infra_id: Optional[str]) -> Optional[str]:
    from chaosgen.config.infra_id import parse_infra_id

    return parse_infra_id(infra_id)[1] if infra_id else None


def _iso(epoch: Any) -> Any:
    import datetime

    if isinstance(epoch, (int, float)):
        return datetime.datetime.fromtimestamp(epoch, datetime.timezone.utc).isoformat()
    return epoch


def _host_rated(row: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """A finished Bare Metal scenario's outcome and resilience class, from its receipts and the run-window evidence
    already cached when its verdict was opened. Never runs Analyze."""
    import json

    from chaosgen.evaluation import host_fault_verdict as hv

    folder = _host_folder()
    report = hv.scenario_verdict(row, hv.scenario_receipts(row, folder))
    cached = hv.effect_path(folder, row["plan"]["run_id"])
    if cached.exists():
        hv.with_effect(report, json.loads(cached.read_text(encoding="utf-8")))
    meta = report.metadata
    return str(meta.get("run_outcome") or "INCONCLUSIVE"), {"class": meta.get("resilience") or "not_judged",
                                                           "reason": meta.get("resilience_reason")}


def _done_scenario(run_id: str) -> dict[str, Any]:
    from chaosgen.storage import host_fault_queue

    row = next((r for r in host_fault_queue.load() if r.get("kind") == "scenario" and r["plan"]["run_id"] == run_id), None)
    if row is None:
        raise HTTPException(404, f"No Bare Metal scenario run {run_id} in the queue history.")
    if row.get("state") != "done":
        raise HTTPException(409, f"Scenario {run_id} is {row.get('state')}; it can be added once it has ended.")
    return row


def _found(name: Optional[str]) -> tuple[str, dict[str, Any]] | None:
    """The Catalog entry with this name and its kind ("template" or "batch"); names are unique across both kinds."""
    from chaosgen.storage import batch_templates, fault_templates

    if not name:
        return None
    for kind, rows in (("template", fault_templates.load_all()), ("batch", batch_templates.load())):
        row = next((r for r in rows if r["name"] == name), None)
        if row is not None:
            return kind, row
    return None


def _taken(name: str) -> bool:
    return _found(name) is not None


def _entry(name: Optional[str]) -> Optional[dict[str, Any]]:
    found = _found(name)
    return found[1] if found else None


def refuse_other_kind(name: str, kind: str) -> None:
    """A template and a batch never share a name, so a run's source_template names one entry (409 otherwise)."""
    found = _found(name)
    if found is not None and found[0] != kind:
        raise HTTPException(409, f"The Catalog already has a {found[0]} named {name}. Choose another name.")


class MarkKnownRequest(BaseModel):
    model_config = {"extra": "forbid"}
    environment: Literal["kubernetes", "host"]
    run_id: str = Field(pattern=r"^[0-9a-f]{12}$|^[0-9a-f]{16}$")
    residual_risk: Optional[str] = Field(None, max_length=500)
    # None: the entry the run was filled from. Another entry only when it holds exactly the run's experiment (a twin).
    name: Optional[str] = Field(None, min_length=1, max_length=60)


def _slots(environment: str, experiment: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
    from chaosgen.storage import fault_templates

    stages = (fault_templates.from_kubernetes_batch(experiment) if environment == "kubernetes"
              else fault_templates.from_host_scenario(experiment))
    return stages, int(experiment.get("gap_seconds", 30))


def _twins(environment: str, experiment: dict[str, Any]) -> list[dict[str, Any]]:
    """Catalog entries that hold exactly the run's experiment (faults, doses, stages, gap; targets may differ)."""
    from chaosgen.storage import batch_templates, fault_templates

    return [{"name": row["name"], "kind": kind, "state": "KNOWN" if row.get("knowledge") else "DESCRIBED"}
            for kind, rows in (("template", fault_templates.load_all()), ("batch", batch_templates.load()))
            for row in rows if _same_experiment(environment, experiment, kind, row)]


def _run(environment: str, run_id: str):
    return _kubernetes_run(run_id) if environment == "kubernetes" else _host_run(run_id)


@router.get("/catalog/twins", summary="Catalog entries that already hold a finished run's experiment (read-only)")
def run_twins(environment: Literal["kubernetes", "host"],
              run_id: str = Query(..., pattern=r"^[0-9a-f]{12}$|^[0-9a-f]{16}$")) -> dict[str, Any]:
    experiment, *_, source = _run(environment, run_id)
    return {"run_id": run_id, "source": source, "twins": [t for t in _twins(environment, experiment) if t["name"] != source]}


def _same_experiment(environment: str, experiment: dict[str, Any], kind: str, entry: dict[str, Any]) -> bool:
    """The run injected the entry's faults, doses, stages and gap; its targets may differ (they are slots)."""
    from chaosgen.storage import fault_templates

    try:
        ran = _slots(environment, experiment)
        if kind == "batch":
            return entry.get("environment", "kubernetes") == environment and ran == _slots(environment, entry["batch"])
        return entry.get("environment") == environment and ran == (entry["stages"], int(entry.get("gap_seconds", 30)))
    except (fault_templates.TemplateError, KeyError, TypeError, ValueError):
        return False


@router.post("/catalog/mark-known",
             summary="Confirm a finished run of a Catalog entry: the entry becomes KNOWN (mutating, never queues)",
             description="Only a run that gave an answer (PASS or FAIL), filled from a Catalog entry and "
                         "still holding its experiment, is accepted. A batch's source template becomes KNOWN with it "
                         "when it holds the same experiment. An entry that is KNOWN already keeps its first record; "
                         "the run is listed in its history.")
def mark_known(body: MarkKnownRequest, lock: MutatingLockDep = None, operator: OperatorDep = None,
               _: GatewaySecretDep = None) -> dict[str, Any]:
    from chaosgen.evaluation import catalog_knowledge as ck
    from chaosgen.storage import batch_templates, fault_templates

    with lock:
        experiment, content_id, outcome, resilience, profile, finished, queued_by, proposal, units, source = \
            _run(body.environment, body.run_id)
        if not ck.answered(outcome):
            raise HTTPException(409, f"This run ended {outcome}: it gave no answer, so it cannot make an entry KNOWN. "
                                     "Repeat it first.")
        require_reason(outcome, resilience, body.residual_risk)
        target = body.name or source
        if not target:
            raise HTTPException(409, "This run was not filled from a Catalog entry. Use Add to Catalog instead.")
        found = _found(target)
        if found is None:
            raise HTTPException(404, f"The Catalog entry {target} was deleted. Use Add to Catalog instead.")
        kind, entry = found
        if entry.get("knowledge"):
            raise HTTPException(409, f"{target} is KNOWN already; this run is listed in its history.")
        if not _same_experiment(body.environment, experiment, kind, entry):
            if target != source:
                raise HTTPException(409, f"{target} does not hold this run's experiment, so this run cannot make it KNOWN.")
            raise HTTPException(409, f"This run changed the faults, doses or stages of {source} in the Run builder. "
                                     "Use Add to Catalog to keep it as a new entry.")
        architecture = entry.get("architecture") or "unknown"
        knowledge = ck.record(
            _signature(body.environment, architecture, _incident_of(proposal, source), units),
            ck.run_result(run_id=body.run_id, environment=body.environment, profile=profile, finished_at=finished,
                          outcome=outcome, resilience=resilience, residual_risk=body.residual_risk, content_id=content_id),
            ck.origin(proposal, queued_by=queued_by, added_by=operator, source_template=source,
                      edited=_edited(proposal, content_id)))
        marked = [target]
        if kind == "batch":
            batch_templates.set_knowledge(target, knowledge)
            parent = _found(entry.get("source_template"))
            if parent and parent[0] == "template" and not parent[1].get("knowledge") \
                    and _same_experiment(body.environment, experiment, "template", parent[1]) \
                    and fault_templates.set_knowledge(parent[1]["name"], knowledge) is not None:
                marked.append(parent[1]["name"])
        elif fault_templates.set_knowledge(target, knowledge) is None:
            raise HTTPException(409, f"{target} was promoted from the command line and cannot be marked here.")
    return {"marked": marked, "knowledge": knowledge}


@router.post("/catalog/from-run",
             summary="Add a finished run to the Catalog as a KNOWN template (mutating, never queues or injects)",
             description="Only a run that gave an answer (PASS or FAIL) is accepted. Saves the experiment the "
                         "operator approved, its targets as slots, with its signature, run result and origin. Filing "
                         "left empty comes from the Catalog entry the run was filled from. A name already in the "
                         "Catalog is refused (409): choose another.")
def add_from_run(body: FromRunRequest, lock: MutatingLockDep = None, operator: OperatorDep = None,
                 _: GatewaySecretDep = None) -> dict[str, Any]:
    from chaosgen.evaluation import catalog_knowledge as ck
    from chaosgen.storage import fault_templates

    with lock:
        experiment, content_id, outcome, resilience, profile, finished, queued_by, proposal, units, source = \
            _run(body.environment, body.run_id)
        if not ck.answered(outcome):
            raise HTTPException(409, f"This run ended {outcome}: it gave no answer, so it cannot make a KNOWN entry. "
                                     "Repeat it first.")
        require_reason(outcome, resilience, body.residual_risk)
        twins = [t["name"] for t in _twins(body.environment, experiment)]
        if twins and not body.separate:
            raise HTTPException(409, f"The Catalog already holds this experiment as {', '.join(twins)}. Mark it KNOWN "
                                     "with this run instead, or save this one as a separate entry.")
        filed = _entry(source) or {}   # the entry the run was filled from lends its filing
        architecture = body.architecture or (filed.get("architecture") if filed.get("architecture") != "unknown" else None) \
            or (_host_architecture(profile) if body.environment == "host" else "unknown")
        name = (body.name or experiment["name"]).strip()
        if _taken(name):
            raise HTTPException(409, f"The Catalog already has an entry named {name}. Choose another name.")
        from chaosgen.schemas.discovery import ArchitectureType

        if architecture not in {a.value for a in ArchitectureType}:
            raise HTTPException(422, f"Unknown architecture {architecture!r}.")
        knowledge = ck.record(
            _signature(body.environment, architecture, _incident_of(proposal, source), units),
            ck.run_result(run_id=body.run_id, environment=body.environment, profile=profile, finished_at=finished,
                          outcome=outcome, resilience=resilience, residual_risk=body.residual_risk, content_id=content_id),
            ck.origin(proposal, queued_by=queued_by, added_by=operator, source_template=source,
                      edited=_edited(proposal, content_id)))
        hypothesis = (body.hypothesis or "").strip() or filed.get("hypothesis") \
            or ((proposal or {}).get("scenario") or {}).get("hypothesis")
        description = (body.description or "").strip() or experiment.get("description") or filed.get("description") \
            or ((proposal or {}).get("scenario") or {}).get("why")
        try:
            stages = (fault_templates.from_kubernetes_batch(experiment) if body.environment == "kubernetes"
                      else fault_templates.from_host_scenario(experiment))
            record = fault_templates.save(name, stages, environment=body.environment, saved_by=operator,
                                          gap_seconds=int(experiment.get("gap_seconds", 30)), description=description,
                                          hypothesis=hypothesis, architecture=architecture,
                                          tags=body.tags or filed.get("tags") or [], knowledge=knowledge)
        except fault_templates.TemplateError as exc:
            raise HTTPException(422, str(exc)) from exc
    return {"saved": True, "name": record["name"], "knowledge": knowledge}


def _kubernetes_run(queue_id: str):
    from chaosgen.advisor.report_store import load_batch_run
    from chaosgen.api.routes.batch import cached_resilience
    from chaosgen.evaluation import batch_verdict as bv

    if len(queue_id) != 12:
        raise HTTPException(422, "A Kubernetes batch run is named by its 12-character queue_id.")
    try:
        verdict = load_batch_run(queue_id, "verdict")
    except FileNotFoundError as exc:
        raise HTTPException(404, f"No verdict saved for batch run {queue_id}.") from exc
    try:
        experiment = load_batch_run(queue_id, "batch")
    except FileNotFoundError as exc:
        raise HTTPException(409, "The batch this run approved was not recorded, so it cannot be saved as it ran.") from exc
    return (experiment, verdict["content_id"], str(verdict.get("outcome") or "INCONCLUSIVE"), cached_resilience(verdict),
            _profile_of(verdict.get("infra_id")), verdict.get("finished_at"), verdict.get("armed_by"),
            _proposal(queued_id=queue_id) or _proposal(id=verdict.get("source_proposal") or ""),
            [t for t in bv.targets(verdict) if t], verdict.get("source_template"))


def _host_run(run_id: str):
    from chaosgen.storage import host_proposals

    if len(run_id) != 16:
        raise HTTPException(422, "A Bare Metal scenario run is named by its 16-character run_id.")
    row = _done_scenario(run_id)
    outcome, resilience = _host_rated(row)
    proposal_id = (row.get("origin") or {}).get("proposal_id") or row.get("source_proposal")
    proposal = host_proposals.get(proposal_id) if proposal_id else None
    units = [step["unit"] for stage in row["request"]["stages"] for step in stage["steps"]]
    return (row["request"], row["approved_hash"], outcome, resilience, row["profile_id"], _iso(row.get("finished_at")),
            row.get("queued_by"), proposal, units, row.get("source_template"))


def _host_architecture(profile_id: str) -> str:
    from chaosgen.config.settings import load_settings

    saved = next((p for p in load_settings().connect.host_profiles if p.profile_id == profile_id), None)
    value = getattr(getattr(saved, "architecture", None), "value", getattr(saved, "architecture", None))
    return value or "unknown"


@router.get("/catalog/runs", summary="Every run filled from one Catalog entry, both axes (read-only, rebuilt on read)")
def entry_runs(name: str = Query(..., min_length=1, max_length=60)) -> dict[str, Any]:
    from chaosgen.advisor.report_store import batch_run_verdicts
    from chaosgen.api.routes.batch import cached_resilience
    from chaosgen.evaluation import catalog_knowledge as ck
    from chaosgen.storage import host_fault_queue

    entry = _entry(name)
    own = ((entry or {}).get("knowledge") or {}).get("run_result", {}).get("run_id")
    runs = []
    for verdict in batch_run_verdicts():
        queue_id = verdict.get("queue_id")
        if verdict.get("source_template") != name and (own is None or queue_id != own):
            continue
        runs.append(ck.history_row(run_id=queue_id, environment="kubernetes", profile=_profile_of(verdict.get("infra_id")),
                                   finished_at=verdict.get("finished_at"), outcome=verdict.get("outcome"),
                                   resilience=cached_resilience(verdict), link={"kind": "batch", "queue_id": queue_id}))
    for row in host_fault_queue.load():
        run_id = row["plan"]["run_id"]
        if row.get("kind") != "scenario" or row.get("state") != "done":
            continue
        if row.get("source_template") != name and (own is None or run_id != own):
            continue
        outcome, resilience = _host_rated(row)
        runs.append(ck.history_row(run_id=run_id, environment="host", profile=row.get("profile_id"),
                                   finished_at=_iso(row.get("finished_at")), outcome=outcome, resilience=resilience,
                                   link={"kind": "host", "run_id": run_id}))
    runs.sort(key=lambda r: str(r["finished_at"] or ""), reverse=True)
    return {"name": name, "known": bool(own), "count": len(runs), "runs": runs}
