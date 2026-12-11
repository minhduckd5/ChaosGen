"""Generate chaos scenarios from the anomalies one Analyze report caught (Track A on Bare Metal, Track B on Kubernetes).

Grouping is the "mix" the user chose on 2026-12-01:
1. This module proposes candidate groups from evidence only: impact windows that overlap in time, a deviation that
   overlapped a user-impact window (the triage's corroborating impact), a shared network path, or one signal that
   deviated on several units together (correlated_deviations). Every other anomaly stays alone.
2. The configured model decides within those groups: one combined scenario per group, or one scenario per anomaly.
   It must cite the anomaly ids each scenario explains and say why.
3. A deterministic validator rejects anything that is not backed by shared evidence or does not pass the same
   host_scenario.check_scenario the Run builder uses (a Kubernetes target brings its own ``check``: the batch Check).
   Without a model, a rule-based draft gives one scenario per anomaly that a unit's own signal can reproduce.
Nothing here runs a fault: a generated scenario still goes through Check, Send to queue and Arm.
"""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Literal, Optional

from pydantic import BaseModel, Field

from chaosgen.evaluation.host_fault_plan import DOSES, FAULTS
from chaosgen.evaluation.host_scenario import check_scenario
from chaosgen.evaluation.telemetry_evidence import MIN_PERSISTENCE

MAX_SCENARIOS = 6
SLACK_SECONDS = 60  # impact windows within a minute of each other count as overlapping


class GenStep(BaseModel):
    unit: str
    fault: str
    dose: int = 0
    seconds: int = 60


class GenStage(BaseModel):
    steps: list[GenStep] = Field(min_length=1)


class GenScenario(BaseModel):
    name: str
    mode: Literal["per_anomaly", "combined"]
    group_id: Optional[str] = None
    explains: list[str] = Field(min_length=1)
    why: str = ""
    stages: list[GenStage] = Field(min_length=1)


class GenReply(BaseModel):
    scenarios: list[GenScenario] = Field(default_factory=list)


# --- 1. anomalies and evidence-backed groups ---------------------------------------------------------------------

def anomalies(report: dict[str, Any]) -> list[dict[str, Any]]:
    """Every anomaly the report caught, with a stable id the model must cite."""
    found: list[dict[str, Any]] = []
    for w in (report.get("user_impact") or {}).get("windows") or []:
        found.append({"id": f"impact:{w['service']}:{w['signal']}:{w['first_minute_end']}", "kind": "user_impact",
                      "service": w["service"], "signal": w["signal"], "start": w["first_minute_end"],
                      "end": w["last_minute_end"], "peak": w.get("peak")})
    for row in report.get("services") or []:
        triage = row.get("triage") or {}
        if not triage.get("experiment_eligible"):
            continue
        for d in triage.get("deviations") or []:
            found.append({"id": f"deviation:{row['service']}:{d['signal']}", "kind": "deviation", "unit": row["service"],
                          "signal": d["signal"], "outside_minutes": d.get("outside_minutes"),
                          "impact": [f"impact:{c['service']}:{c['signal']}:{c['first_minute_end']}"
                                     for c in triage.get("corroborating_impact") or []]})
    for p in report.get("network_paths") or []:
        if p["status"] in ("path_suspected", "unit_candidate", "callee_slow"):
            found.append({"id": f"path:{p['caller']}:{p['callee']}:{p['first_minute_end']}", "kind": "network_path",
                          "caller": p["caller"], "callee": p["callee"], "status": p["status"], "start": p["first_minute_end"],
                          "end": p["last_minute_end"], "units": list(p.get("units") or [])})
    return found


def groups(report: dict[str, Any], found: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Connected anomalies, with the evidence that links each pair. Only groups of two or more are returned."""
    ids = [a["id"] for a in found]
    parent = {i: i for i in ids}
    why: dict[str, set[str]] = {}

    def root(i: str) -> str:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def link(a: str, b: str, reason: str) -> None:
        if a in parent and b in parent and a != b:
            parent[root(a)] = root(b)
            why.setdefault(a, set()).add(reason)
            why.setdefault(b, set()).add(reason)

    timed = [a for a in found if "start" in a]
    for i, a in enumerate(timed):
        for b in timed[i + 1:]:
            if a["start"] <= b["end"] + SLACK_SECONDS and b["start"] <= a["end"] + SLACK_SECONDS:
                link(a["id"], b["id"], "overlapping in time")
    for a in found:
        for impact in a.get("impact") or []:
            link(a["id"], impact, "deviation during the user impact")
        if a["kind"] == "network_path":
            for b in found:
                # the same entry point an hour later is another incident: a path links only what overlaps it
                if (b.get("kind") == "user_impact" and b["service"] in (a["caller"], a["callee"])
                        and b["start"] <= a["end"] + SLACK_SECONDS and a["start"] <= b["end"] + SLACK_SECONDS):
                    link(a["id"], b["id"], "same network path")
                if b.get("kind") == "deviation" and b["unit"] in a["units"]:
                    link(a["id"], b["id"], "unit on the slow path")
    for signal, shared in (report.get("correlated_deviations") or {}).items():
        members = [a["id"] for a in found if a.get("kind") == "deviation" and a["signal"] == signal
                   and a["unit"] in shared.get("services", [])]
        for other in members[1:]:
            link(members[0], other, f"{signal} deviated on several units together")
    buckets: dict[str, list[str]] = {}
    for i in ids:
        buckets.setdefault(root(i), []).append(i)
    out = []
    for n, members in enumerate(m for m in buckets.values() if len(m) > 1):
        out.append({"id": f"group-{n + 1}", "anomalies": members,
                    "evidence": sorted({r for m in members for r in why.get(m, ())})})
    return out


# --- 2. the model's proposal (or the rule-based fallback) ----------------------------------------------------------

RESTART = r"^(pod_lifecycle|restarts)$"
CPU = r"^(host_cpu_busy|jvm_cpu|cpu_usage_\w+|cpu_throttled|container_cpu|container_throttled)$"
MEMORY = r"^(host_memory_used|jvm_heap_used|jvm_nonheap_used|memory_usage|memory_working_set|container_memory)$"
TRAFFIC = r"^(host_|container_)?(rx|tx)_bytes$"
HEAP = r"^(jvm_heap_after_gc|jvm_gc_per_minute)$"   # heap pressure: the heap fault, not a memory limit (OOM kill)
RULES = {  # a unit's own signal → the fault that reproduces it, lowest rung (same as the Run builder draft)
    RESTART: ("kill", 0, 30),
    CPU: ("cpu", 10, 60),
    MEMORY: ("memory", 64, 60),
    TRAFFIC: ("latency", 100, 60),
    HEAP: ("heap", 256, 180),
}


def topology(profile: Any) -> dict[str, Any]:
    t = profile.telemetry
    return {"units": [{"name": u.name, "role": u.role, "host": u.ssh_host, "service": u.service,
                       "allowed_faults": list(u.allowed_faults)} for u in t.units],
            "entry_points": [{"name": e.name, "forwards_to": getattr(e, "upstream", "") or None} for e in t.entry_points],
            "doses": {f: ({"unit": DOSES[f][0], "low": DOSES[f][1], "high": DOSES[f][2]} if DOSES[f] else None)
                      for f in FAULTS if any(f in u.allowed_faults for u in t.units)},
            "seconds": {"low": 10, "high": t.max_fault_seconds}}


SYSTEM = """You design chaos-engineering scenarios for a running system. The anomalies below were observed in it.
Propose scenarios that reproduce them in a controlled way, so the operator can test whether the system handles the
incident and recovers. Reply with one JSON object: {"scenarios": [{"name", "mode", "group_id", "explains", "why",
"stages": [{"steps": [{"unit", "fault", "dose", "seconds"}]}]}]}.
Rules:
- explains lists the anomaly ids the scenario reproduces; why says what links them and how the faults cause them.
- mode "per_anomaly": exactly one anomaly id. mode "combined": two or more ids that are ALL in one candidate group
  (set group_id). Never combine anomalies from different groups or ungrouped anomalies.
- Use only units with role "target" and only their allowed_faults. Dose within the fault's range (0 for kill/stop);
  seconds within the given range. Start low: the operator raises the dose after a clean run.
- Stages run one after another; steps inside one stage run together and must be on different units.
- Every anomaly in explains must be reproduced by a fault in the scenario: a restart needs kill or stop on that unit,
  a cpu deviation needs cpu on that unit, a memory deviation needs memory on that unit, heap pressure (jvm_heap_after_gc,
  jvm_gc_per_minute) needs heap on that unit (dose = the new heap limit in MiB; smaller is harsher; the validator sets
  it from the heap limit seen in the window and runs heap at least 180 s), a suspected network path needs
  latency, loss or partition, a slow callee needs a resource fault behind it (cpu, memory, kill, stop, or a database
  fault db_block / db_pause / db_stop on the database unit). Anomalies with reproducible=false (user-impact windows,
  deviations on protected units) are effects and need no fault of their own, but a scenario must also explain at
  least one reproducible cause.
- catalog_hints (when present) are judged or saved experiments related to this incident, closest first, with what users
  felt and the residual risk an operator accepted. Learn from them: reuse a dose that gave an answer, do not repeat one
  that collapsed without reason. They are not this incident: still explain only these anomalies.
- recent_rejections (when present) are proposals an operator rejected on this system, with the reason when given. Do not
  propose them again.
- At most 6 scenarios. No prose outside the JSON."""


def ask_model(provider: Any, report_view: dict[str, Any], mode: str,
              rejected: Optional[list[dict[str, Any]]] = None) -> GenReply:
    body = {**report_view, "requested_mode": "per_anomaly only" if mode == "per_anomaly" else
            "mix: decide per candidate group whether to combine or split"}
    if rejected:  # the one retry: what the validator refused, and why
        body["your_previous_proposals_were_rejected"] = [{"name": r["scenario"]["name"], "reason": r["reason"]} for r in rejected]
    return provider.complete(SYSTEM, json.dumps(body, separators=(",", ":")), GenReply)


def fallback(found: list[dict[str, Any]], profile: Any) -> GenReply:
    """One scenario per anomaly a unit's own signal (or one latency-capable unit for a slow path) can reproduce."""
    units = {u.name: u for u in profile.telemetry.units if u.role == "target"}
    latency = [u for u in units.values() if "latency" in u.allowed_faults]
    out: list[GenScenario] = []
    for a in found:
        step = None
        if a["kind"] == "deviation" and a["unit"] in units:
            for pattern, (fault, dose, seconds) in RULES.items():
                if re.match(pattern, a["signal"]) and fault in units[a["unit"]].allowed_faults:
                    step = GenStep(unit=a["unit"], fault=fault, dose=dose, seconds=seconds)
                    break
        elif a["kind"] == "network_path" and a["status"] == "path_suspected" and len(latency) == 1:
            step = GenStep(unit=latency[0].name, fault="latency", dose=100, seconds=60)
        if step:
            out.append(GenScenario(name=f"repro-{step.fault}-{step.unit}"[:60], mode="per_anomaly", explains=[a["id"]],
                                   why=f"rule: {a.get('signal') or a.get('status')} on {step.unit}",
                                   stages=[GenStage(steps=[step])]))
    return GenReply(scenarios=out)


# --- 3. validation --------------------------------------------------------------------------------------------------

# Which faults reproduce a unit's own signal. A user-impact window is an effect, so it needs no fault of its own.
REPRODUCES = [
    (RESTART, {"kill", "stop"}),
    (CPU, {"cpu"}),
    (MEMORY, {"memory"}),
    (TRAFFIC, {"latency", "loss", "partition"}),
    (HEAP, {"heap"}),
]
LOWEST_DOSE = {"cpu": 10, "memory": 64, "latency": 100, "loss": 5}  # the Run builder's first rung; raise it after a clean run
MILDEST_HEAP = 256  # heap is the other way round: the first rung is the largest limit; lower it after a clean run
# A heap run must outlast Analyze's persistence rule after the JVM restarts onto the smaller heap (about 30-60 s), or
# heap-after-GC is out for one minute only and the run is judged on restarts (2026-12-05: 120 s missed, 300 s named it).
HEAP_MIN_SECONDS = MIN_PERSISTENCE * 60 + 60
# The JVM's reported heap max (jvm_memory_max_bytes, area=heap) leaves out one survivor space under Serial GC, so it
# reads below -Xmx; measured on plan12 at 768 MiB (742.4 reported) and 36 MiB (34.8 reported), the same 1.0345 both times.
REPORTED_TO_XMX = 1.0345
MIB = 1 << 20
RESOURCE_FAULTS = {"cpu", "memory", "kill", "stop", "db_block", "db_pause", "db_stop", "heap"}
NETWORK_FAULTS = {"latency", "loss", "partition"}


def reproducible(anomaly: dict[str, Any], profile: Any) -> bool:
    """Whether some allowed fault could cause this anomaly. A deviation on a protected unit, or one no allowed fault on
    its unit matches, can only be an effect of faults elsewhere (e.g. backend-host CPU while the JVM on the same VM
    restarts). User-impact windows are always effects."""
    if anomaly["kind"] == "user_impact":
        return False
    if anomaly["kind"] != "deviation":
        return True
    unit = next((u for u in profile.telemetry.units if u.name == anomaly["unit"]), None)
    wanted = next((faults for pattern, faults in REPRODUCES if re.match(pattern, anomaly["signal"])), set())
    return unit is not None and unit.role == "target" and bool(wanted & set(unit.allowed_faults))


def uncovered(explains: list[str], steps: list[dict[str, Any]], by_id: dict[str, dict[str, Any]]) -> list[str]:
    """Explained anomalies no step reproduces. A deviation needs a matching fault on its own unit; a suspected path
    needs added latency; a slow callee needs a resource fault on a unit of the path (any unit when the path names
    none). A scenario that explains only user-impact windows names no cause, so it is uncovered too."""
    missing = []
    for anomaly_id in explains:
        a = by_id[anomaly_id]
        if not a.get("reproducible", True) and a["kind"] == "deviation":
            continue  # an effect: no fault can run on that unit
        if a["kind"] == "deviation":
            wanted = next((faults for pattern, faults in REPRODUCES if re.match(pattern, a["signal"])), set())
            if not any(st["unit"] == a["unit"] and st["fault"] in wanted for st in steps):
                missing.append(f"{anomaly_id} needs {' or '.join(sorted(wanted)) or 'a fault that no wrapper fault provides'}"
                               f" on {a['unit']}")
        elif a["kind"] == "network_path":
            if a["status"] == "path_suspected":
                ok = any(st["fault"] in NETWORK_FAULTS for st in steps)
                need = "a network fault on the path (latency, loss or partition)"
            else:
                ok = any(st["fault"] in RESOURCE_FAULTS and (not a["units"] or st["unit"] in a["units"]) for st in steps)
                need = "a resource fault on " + (", ".join(a["units"]) if a["units"] else "a unit behind the callee")
            if not ok:
                missing.append(f"{anomaly_id} needs {need}")
    if not any(by_id[e].get("reproducible", by_id[e]["kind"] != "user_impact") for e in explains):
        missing.append("it explains only effects (user-impact windows or deviations no allowed fault can cause); "
                       "name the deviation or path that causes them")
    return missing


def heap_limits(report: dict[str, Any]) -> dict[str, tuple[int, float]]:
    """{unit: (dose, reported MiB)} for units whose heap limit fell in the window: the lowest reported heap max is
    under 90 % of its baseline median. The dose is that limit as -Xmx, so a generated run reproduces the incident's
    heap instead of starting at the mildest rung. Units without such evidence are absent."""
    out = {}
    for row in report.get("services") or []:
        signal = (row.get("signals") or {}).get("jvm_heap_max") or {}
        low = (signal.get("minimum") or {}).get("value")
        base = (signal.get("baseline_comparison") or {}).get("median")
        if low and base and low < 0.9 * base:
            dose = round(low / MIB * REPORTED_TO_XMX)
            out[row["service"]] = (max(dose, DOSES["heap"][1]), round(low / MIB, 1))
    return out


def clamp(request: dict[str, Any], heap: Optional[dict[str, tuple[int, float]]] = None,
          max_seconds: Optional[int] = None) -> list[str]:
    """Set doses in place: every dose above the first rung is lowered to it, except heap, which takes the window's own
    heap limit when the evidence shows one (else its mildest rung) and runs at least HEAP_MIN_SECONDS (capped by the
    profile's limit). Returns what changed, one line each."""
    notes, heap = [], heap or {}
    for s_index, stage in enumerate(request["stages"], 1):
        for step in stage["steps"]:
            where = f"stage {s_index}: {step['fault']} on {step['unit']}"
            if step["fault"] == "heap":
                seen = heap.get(step["unit"])
                if seen and step["dose"] != seen[0]:
                    notes.append(f"dose set from the evidence (heap limit fell to {seen[1]} MiB in the window): "
                                 f"{where} {step['dose']} -> {seen[0]}")
                    step["dose"] = seen[0]
                elif not seen and step["dose"] < MILDEST_HEAP:
                    notes.append(f"dose set to the first rung: {where} {step['dose']} -> {MILDEST_HEAP}")
                    step["dose"] = MILDEST_HEAP
                floor = min(HEAP_MIN_SECONDS, max_seconds or HEAP_MIN_SECONDS)
                if step["seconds"] < floor:
                    notes.append(f"duration raised so Analyze can judge heap after GC ({MIN_PERSISTENCE} min must "
                                 f"persist): {where} {step['seconds']} s -> {floor} s")
                    step["seconds"] = floor
                elif max_seconds and step["seconds"] > max_seconds:
                    step["seconds"] = max_seconds
                continue
            low = LOWEST_DOSE.get(step["fault"])
            if low is not None and step["dose"] > low:
                notes.append(f"dose set to the first rung: {where} {step['dose']} -> {low}")
                step["dose"] = low
    return notes

def validate(reply: GenReply, found: list[dict[str, Any]], candidate_groups: list[dict[str, Any]], profile: Any,
             mode: str, max_parallel: int,
             heap: Optional[dict[str, tuple[int, float]]] = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    known = {a["id"] for a in found}
    by_id = {a["id"]: a for a in found}
    group_of = {m: g["id"] for g in candidate_groups for m in g["anomalies"]}
    accepted: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    seen: set[str] = set()
    for s in reply.scenarios[:MAX_SCENARIOS * 2]:
        proposal = s.model_dump()

        def refuse(reason: str) -> None:
            rejected.append({"scenario": proposal, "reason": reason})
        unknown = [e for e in s.explains if e not in known]
        if unknown:
            refuse(f"cites anomalies that were not observed: {', '.join(unknown)}")
            continue
        if s.mode == "per_anomaly" and len(s.explains) != 1:
            refuse("one scenario per anomaly must explain exactly one anomaly")
            continue
        if s.mode == "combined":
            if mode == "per_anomaly":
                refuse("combined scenarios were not requested")
                continue
            owners = {group_of.get(e) for e in s.explains}
            if len(s.explains) < 2 or None in owners or len(owners) != 1:
                refuse("combines anomalies without shared evidence (they are not in one candidate group)")
                continue
        request = {"name": re.sub(r"[^A-Za-z0-9._-]+", "-", s.name).strip("-")[:60] or "generated",
                   "gap_seconds": 30, "stages": [{"steps": [st.model_dump() for st in stage.steps]} for stage in s.stages]}
        missing = uncovered(s.explains, [st for stage in request["stages"] for st in stage["steps"]], by_id)
        if missing:
            refuse("does not reproduce what it claims to explain: " + "; ".join(missing))
            continue
        clamped = clamp(request, heap, getattr(getattr(profile, "telemetry", None), "max_fault_seconds", None))
        own_check = getattr(profile, "check", None)  # a Kubernetes target checks with the batch Check
        result = own_check(request, max_parallel) if callable(own_check) else check_scenario(profile, request, max_parallel)
        if not result["valid"]:
            refuse("does not pass Check: " + "; ".join(f"{c['where']} {c['check']}: {c['detail']}"
                                                      for c in result["checks"] if c["status"] != "pass"))
            continue
        if result["content_id"] in seen:
            refuse("duplicate of another proposal")
            continue
        seen.add(result["content_id"])
        accepted.append({**({"batch": result["batch"]} if "batch" in result else {}), "name": request["name"], "mode": s.mode, "group_id": group_of.get(s.explains[0]) if s.mode == "combined" else None,
                         "explains": s.explains, "why": s.why, "request": request, "content_id": result["content_id"],
                         "estimated_seconds": result["estimated_seconds"],
                         "adjustments": clamped})
        if len(accepted) == MAX_SCENARIOS:
            break
    return accepted, rejected


def _cause(exc: BaseException) -> str:
    """The innermost error type and HTTP status, never its message (a provider message can echo request details).
    Instructor wraps a refused request in its retry error, which would otherwise hide a 401."""
    seen, inner = set(), exc
    while inner is not None and id(inner) not in seen:
        seen.add(id(inner))
        nxt = inner.__cause__ or inner.__context__
        if nxt is None:
            failed = getattr(inner, "failed_attempts", None) or []
            nxt = getattr(failed[-1], "exception", None) if failed else None
        if nxt is None:
            break
        inner = nxt
    status = getattr(inner, "status_code", None) or getattr(getattr(inner, "response", None), "status_code", None)
    return f"{type(inner).__name__}{f' HTTP {status}' if status else ''}"


def generate(report: dict[str, Any], profile: Any, *, mode: str = "mix", max_parallel: int = 3,
             provider_factory: Optional[Callable[[], Any]] = None,
             hints: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """``provider_factory`` builds the configured LLM provider; None (or a failure) uses the rule-based fallback.
    ``hints`` (catalog_lookup.hints) go to the model only; the result records which ones it was given."""
    found = anomalies(report)
    candidate_groups = groups(report, found)
    base = {"anomalies": found, "groups": candidate_groups, "mode": mode}
    if not found:
        return {**base, "status": "no_anomalies", "scenarios": [], "rejected": []}
    for a in found:
        a["reproducible"] = reproducible(a, profile)
    view = {"topology": topology(profile), "anomalies": found, "candidate_groups": candidate_groups}
    given = {k: v for k, v in (hints or {}).items() if v}
    rejection_ids = [r["id"] for r in given.get("recent_rejections", []) if r.get("id")]
    if "recent_rejections" in given:   # proposal ids are for the record, not the model
        given["recent_rejections"] = [{k: v for k, v in r.items() if k != "id"} for r in given["recent_rejections"]]
    source, note = "fallback", None
    reply, provider = None, None
    if provider_factory is not None:
        try:
            provider = provider_factory()
            reply = ask_model(provider, {**view, **given}, mode)
            source = "model"
        except Exception as exc:  # noqa: BLE001 - a missing key, timeout or malformed reply falls back, and says so
            note = f"model unavailable ({_cause(exc)}); used the rule-based draft"
    if reply is None:
        reply = fallback(found, profile)
    heap = heap_limits(report)
    accepted, rejected = validate(reply, found, candidate_groups, profile, mode, max_parallel, heap)
    retried = False
    if source == "model" and rejected:
        # one retry, never more: the model sees what the validator refused and why
        try:
            again, still = validate(ask_model(provider, {**view, **given}, mode, rejected), found, candidate_groups, profile, mode,
                                    max_parallel, heap)
            retried = True
            ids = {a["content_id"] for a in accepted}
            accepted += [a for a in again if a["content_id"] not in ids][:max(0, MAX_SCENARIOS - len(accepted))]
            rejected = [{**r, "round": 1} for r in rejected] + [{**r, "round": 2} for r in still]
        except Exception as exc:  # noqa: BLE001
            note = f"retry unavailable ({_cause(exc)}); kept the first answer"
    return {**base, "kind": getattr(profile, "kind", "host"), "status": "generated" if accepted else "none_valid",
            "source": source, "note": note,
            "retried": retried, "scenarios": accepted, "rejected": rejected,
            "hints": {"entries": [h["name"] for h in given.get("catalog_hints", [])],
                      "rejections": len(given.get("recent_rejections", [])),
                      "rejection_ids": rejection_ids} if source == "model" and given else None}
