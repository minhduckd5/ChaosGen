"""Catalog templates: a fault configuration without its targets.

A template keeps the fault kind, its parameters or dose, the duration, the stage order and the gap, and leaves only the
target (a Kubernetes workload or a Bare Metal unit) empty. Steps that share a target share a slot letter (A, B, ...),
so the Run builder asks for each target once.

The Catalog is a knowledge base of experiments with two kinds: these templates and the batches in
chaosgen/storage/batch_templates.py (the same configuration with its targets filled). An entry saved before any run is
DESCRIBED. It becomes KNOWN when an operator confirms a finished run of it that gave an answer, or adds such a run as a
new entry (chaosgen/api/routes/catalog_runs.py); its ``knowledge`` then holds the signature it answers, the run result
and its origin (chaosgen/evaluation/catalog_knowledge.py).

The built-in templates are written in chaosgen/advisor/scenario_catalog.py; this file is seeded from them the first time
it is read, after which they are ordinary records that can be deleted (and restored). Templates promoted from a finished
run stay in chaosgen/advisor/promoted_store.py, which owns their acceptance criteria; they are listed and deleted through
this module so the Catalog shows one kind.
"""
from __future__ import annotations

import json
import logging
import os
import string
import threading
import time
from pathlib import Path
from typing import Any, Iterable

from chaosgen.storage.atomic_io import replace_with_retry

logger = logging.getLogger(__name__)

PATH_ENV = "CHAOSGEN_TEMPLATES_FILE"
SCHEMA = "chaosgen-templates/1"
_LOCK = threading.RLock()


class TemplateError(ValueError):
    """The template cannot be saved as given."""


def default_path() -> Path:
    override = os.environ.get(PATH_ENV)
    if override:
        return Path(override)
    from chaosgen.config.paths import CONFIG_DIR

    return CONFIG_DIR / "templates.json"


# --- conversion ---------------------------------------------------------------------------------------------------

def _slot(index: int) -> str:
    letters = string.ascii_uppercase
    return letters[index] if index < len(letters) else f"T{index + 1}"


def _record(name: str, *, environment: str, stages: list[dict[str, Any]], gap_seconds: int = 30,
            description: str | None = None, hypothesis: str | None = None, architecture: str = "unknown",
            tags: Iterable[str] = (), source: str = "saved", unavailable_reason: str | None = None,
            acceptance_criteria: dict[str, Any] | None = None, saved_by: str | None = None,
            saved_at: str | None = None, knowledge: dict[str, Any] | None = None) -> dict[str, Any]:
    extra = {"knowledge": knowledge} if knowledge is not None else {}
    return {**extra, "name": name, "description": description or None, "hypothesis": hypothesis or None,
            "architecture": architecture or "unknown", "tags": sorted(set(tags)), "source": source,
            "environment": environment, "unavailable_reason": unavailable_reason,
            "acceptance_criteria": acceptance_criteria, "gap_seconds": gap_seconds, "stages": stages,
            "saved_by": saved_by, "saved_at": saved_at}


def _value(enum_or_str: Any) -> str:
    return getattr(enum_or_str, "value", enum_or_str) or "unknown"


def _experiment_stages(experiment: Any) -> list[dict[str, Any]]:
    """One stage; every fault of the experiment runs together on the experiment's one target (slot A)."""
    from chaosgen.advisor.promoted_store import experiment_to_dict

    faults = experiment_to_dict(experiment)["faults"]
    return [{"steps": [{"slot": "A", "faults": [fault]} for fault in faults]}] if faults else []


def from_catalog_entry(entry: Any, source: str) -> dict[str, Any]:
    """A built-in or promoted CatalogEntry as a template: its experiment's faults, its target left out."""
    stages: list[dict[str, Any]] = []
    try:
        if entry.experiment_factory is not None:
            stages = _experiment_stages(entry.build())
    except Exception as exc:  # an entry that cannot be built is listed with its reason, never dropped silently
        logger.warning("Catalog entry %r cannot be built: %s", entry.name, exc)
    return _record(entry.name, environment="kubernetes", stages=stages, description=entry.description,
                   hypothesis=getattr(entry, "hypothesis", None), architecture=_value(entry.architecture),
                   tags=entry.tags or [], source=source, unavailable_reason=entry.unavailable_reason,
                   acceptance_criteria=getattr(entry, "acceptance_criteria", None))


def builtin_records() -> list[dict[str, Any]]:
    from chaosgen.advisor.scenario_catalog import _CATALOG_ENTRIES

    return [from_catalog_entry(entry, "builtin") for entry in _CATALOG_ENTRIES]


def _promoted_records() -> list[dict[str, Any]]:
    from chaosgen.advisor import promoted_store

    rows = []
    for record in promoted_store.get_default_store().load_records_safe():
        row = from_catalog_entry(record.to_catalog_entry(), "promoted")
        row.update(saved_by=record.approved_by, saved_at=record.promoted_at)
        rows.append(row)
    return rows


def _validate_kubernetes_fault(fault: dict[str, Any]) -> dict[str, Any]:
    from chaosgen.advisor.promoted_store import _rebuild_fault

    try:
        return _rebuild_fault(fault).model_dump(mode="json")
    except Exception as exc:
        raise TemplateError(f"Not a valid fault: {exc}") from exc


def from_kubernetes_batch(batch: dict[str, Any]) -> list[dict[str, Any]]:
    """Stages of a Kubernetes batch without its targets: each distinct namespace/workload becomes a slot."""
    slots: dict[tuple[str, str], str] = {}
    stages = []
    for stage in batch.get("stages") or []:
        steps = []
        for step in stage.get("steps") or []:
            target = step.get("target") or {}
            key = ((target.get("namespace") or "default").strip(), (target.get("name") or "").strip())
            slot = slots.setdefault(key, _slot(len(slots)))
            faults = [_validate_kubernetes_fault(f) for f in step.get("faults") or []]
            if not faults:
                raise TemplateError("Every step needs a fault.")
            steps.append({"slot": slot, "faults": faults})
        if not steps:
            raise TemplateError("Every stage needs a step.")
        stages.append({"steps": steps})
    if not stages:
        raise TemplateError("A template needs at least one stage.")
    return stages


def from_host_scenario(request: dict[str, Any]) -> list[dict[str, Any]]:
    """Stages of a Bare Metal scenario without its units: each distinct unit becomes a slot."""
    from chaosgen.evaluation.host_fault_plan import DOSES, FAULTS

    slots: dict[str, str] = {}
    stages = []
    for stage in request.get("stages") or []:
        steps = []
        for step in stage.get("steps") or []:
            fault, dose, seconds = step.get("fault"), int(step.get("dose") or 0), int(step.get("seconds") or 0)
            if fault not in FAULTS:
                raise TemplateError(f"{fault!r} is not a Bare Metal fault.")
            limits = DOSES[fault]
            if limits is not None and not limits[1] <= dose <= limits[2]:
                raise TemplateError(f"{fault} dose {dose} is outside {limits[1]}-{limits[2]} {limits[0]}.")
            if not 1 <= seconds <= 3600:
                raise TemplateError(f"{fault} duration {seconds}s is outside 1-3600 s.")
            slot = slots.setdefault(str(step.get("unit") or ""), _slot(len(slots)))
            steps.append({"slot": slot, "fault": fault, "dose": dose if limits is not None else 0, "seconds": seconds})
        if not steps:
            raise TemplateError("Every stage needs a step.")
        stages.append({"steps": steps})
    if not stages:
        raise TemplateError("A template needs at least one stage.")
    return stages


# --- the store ----------------------------------------------------------------------------------------------------

def _read(path: Path) -> list[dict[str, Any]] | None:
    if not path.is_file():
        return None
    try:
        body = json.loads(path.read_text(encoding="utf-8"))
        if body.get("schema") != SCHEMA:
            raise ValueError("unknown schema")
        return list(body["templates"])
    except Exception as exc:  # an unreadable file must not take the Catalog down, and is never overwritten by a seed
        logger.error("Templates at %s are unreadable: %s", path, exc)
        return []


def _write(path: Path, templates: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump({"schema": SCHEMA, "templates": templates}, handle, indent=1)
        handle.flush()
        os.fsync(handle.fileno())
    replace_with_retry(temporary, path)


def load_saved(path: Path | None = None) -> list[dict[str, Any]]:
    """Built-in and saved templates; the first read seeds the file with the built-ins."""
    path = path or default_path()
    with _LOCK:
        rows = _read(path)
        if rows is None:
            rows = builtin_records()
            _write(path, rows)
        return rows


def load_all(path: Path | None = None) -> list[dict[str, Any]]:
    """Every template the Catalog lists: built-in, saved and promoted."""
    saved = load_saved(path)
    names = {row["name"] for row in saved}
    return saved + [row for row in _promoted_records() if row["name"] not in names]


def save(name: str, stages: list[dict[str, Any]], *, environment: str, saved_by: str, gap_seconds: int = 30,
         description: str | None = None, hypothesis: str | None = None, architecture: str = "unknown",
         tags: Iterable[str] = (), knowledge: dict[str, Any] | None = None, path: Path | None = None) -> dict[str, Any]:
    """Insert or replace the template with this name. A promoted template's name is not taken over. ``knowledge``
    (Add to Catalog from a finished run) makes it KNOWN; its source is then "known"."""
    path = path or default_path()
    if any(row["name"] == name for row in _promoted_records()):
        raise TemplateError(f"A template promoted from a run is already named {name!r}. Choose another name.")
    record = _record(name, environment=environment, stages=stages, gap_seconds=gap_seconds, description=description,
                     hypothesis=hypothesis, architecture=architecture, tags=tags, saved_by=saved_by,
                     saved_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), knowledge=knowledge,
                     source="known" if knowledge is not None else "saved")
    with _LOCK:
        rows = [row for row in load_saved(path) if row["name"] != name]
        _write(path, rows + [record])
    return record


def delete(name: str, path: Path | None = None) -> bool:
    """Remove a built-in, saved or promoted template. Returns False when none has this name."""
    path = path or default_path()
    with _LOCK:
        rows = load_saved(path)
        kept = [row for row in rows if row["name"] != name]
        if len(kept) != len(rows):
            _write(path, kept)
            return True
    from chaosgen.advisor import promoted_store

    return promoted_store.get_default_store().delete_by_name(name)


def set_knowledge(name: str, knowledge: dict[str, Any], path: Path | None = None) -> dict[str, Any] | None:
    """Make the stored template with this name KNOWN. None when there is none (a promoted one lives elsewhere)."""
    path = path or default_path()
    with _LOCK:
        rows = load_saved(path)
        row = next((r for r in rows if r["name"] == name), None)
        if row is None:
            return None
        row["knowledge"] = knowledge
        _write(path, rows)
    return row


def restore_builtins(path: Path | None = None) -> list[str]:
    """Add back every built-in template that is missing; names already in use are left alone."""
    path = path or default_path()
    with _LOCK:
        rows = load_saved(path)
        names = {row["name"] for row in rows}
        missing = [row for row in builtin_records() if row["name"] not in names]
        if missing:
            _write(path, rows + missing)
    return [row["name"] for row in missing]
