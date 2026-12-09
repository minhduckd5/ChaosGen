"""Catalog lookup before generation: a KNOWN entry with exactly the incident's signals is reused and nothing is
generated; anything else is new, with partly matching entries listed beside it. Synthetic data only."""
from __future__ import annotations

import asyncio

from chaosgen.evaluation import catalog_knowledge as ck
from chaosgen.evaluation import catalog_lookup
from chaosgen.evaluation.host_scenario_generator import anomalies
from chaosgen.storage import catalog_lookups, fault_templates, host_proposals
from chaosgen.api.routes.host_faults import auto_generate as REAL_AUTO_GENERATE
from tests.test_host_proposals import H, SYSTEM, client, generate  # noqa: F401 - client is a fixture
from tests.test_host_scenario_generator import REPORT

LATENCY = [{"id": "impact:web:latency_p95:1", "kind": "user_impact", "signal": "latency_p95"}]
ERRORS = [{"id": "impact:web:error_rate:1", "kind": "user_impact", "signal": "error_rate"}]
CPU = [{"id": "deviation:db:cpu:1", "kind": "deviation", "signal": "cpu"}]


def known(name, found, *, kind="template", environment="host", finished="2026-12-01T00:00:00+00:00", profile=SYSTEM,
          recorded=True):
    sig = ck.signature(environment, "unknown", found, [])
    sig["recorded"] = recorded
    return kind, {"name": name, "knowledge": ck.record(sig, ck.run_result(
        run_id="a" * 16, environment=environment, profile=profile, finished_at=finished, outcome="PASS",
        resilience={"class": "resilient"}, residual_risk=None), ck.origin(None, queued_by="o", added_by="o",
                                                                          source_template=None))}


def index(*entries, saved_from=None):
    return {"entries": list(entries), "saved_from": saved_from or {}}


def look(found, *entries, saved_from=None, profiles=(SYSTEM,)):
    return catalog_lookup.lookup("host", found, profiles, index(*entries, saved_from=saved_from))


def test_only_an_exact_signal_match_of_the_same_environment_is_known():
    both = LATENCY + ERRORS
    hit = look(both, known("multi", both))
    assert hit["state"] == "known" and hit["match"]["name"] == "multi" and hit["match"]["expectation_verdict"] == "PASS"
    single = look(LATENCY, known("single", LATENCY), known("multi", both))
    assert single["match"]["name"] == "single"                      # stage count follows from the match
    assert [(r["name"], r["relation"]) for r in single["related"]] == [("multi", "has_extra_faults")]


def test_partial_overlaps_are_new_and_listed_never_joined():
    found = look(LATENCY + ERRORS, known("lat", LATENCY), known("err", ERRORS), known("wide", LATENCY + ERRORS + CPU))
    assert found["state"] == "new" and found["match"] is None
    assert {(r["name"], r["relation"]) for r in found["related"]} == \
        {("lat", "covers_part"), ("err", "covers_part"), ("wide", "has_extra_faults")}
    assert look(LATENCY + CPU, known("x", LATENCY + ERRORS))["related"][0]["relation"] == "shares_signals"


def test_another_environment_and_a_batch_on_another_profile_are_related_not_known():
    other_env = look(LATENCY, known("k8s", LATENCY, environment="kubernetes"))
    assert other_env["state"] == "new" and other_env["related"][0]["relation"] == "other_environment"
    elsewhere = look(LATENCY, known("b", LATENCY, kind="batch", profile="another-profile"))
    assert elsewhere["state"] == "new" and elsewhere["related"][0]["relation"] == "targets_on_another_profile"
    assert look(LATENCY, known("b", LATENCY, kind="batch"))["state"] == "known"   # it ran on this profile


def test_several_exact_matches_pick_the_latest_answered_run_and_list_the_others():
    found = look(LATENCY, known("old", LATENCY, finished="2026-11-01T00:00:00+00:00"),
                 known("new", LATENCY, finished="2026-12-05T00:00:00+00:00"))
    assert found["match"]["name"] == "new" and [r["name"] for r in found["others"]] == ["old"]


def test_described_entries_saved_from_a_proposal_are_offered_and_hand_built_ones_never_match():
    found = look(LATENCY, ("template", {"name": "saved"}), ("template", {"name": "by-hand"}),
                 known("unrecorded", LATENCY, recorded=False),
                 saved_from={"saved": {"environment": "host", "signals": catalog_lookup.signals_of(LATENCY)}})
    assert found["state"] == "new" and [r["name"] for r in found["described"]] == ["saved"]
    assert found["related"] == []
    assert look([], known("any", LATENCY))["state"] == "new"         # no signals: nothing to match


def make_known(client, signals_from):
    """A KNOWN template saved from a real proposal, its signature set from the given anomalies."""
    [proposal, *_] = client.get("/v1/host-proposals").json()["items"]
    name = client.post(f"/v1/host-proposals/{proposal['id']}/template", headers=H).json()["name"]
    _, row = known(name, signals_from)
    fault_templates.set_knowledge(name, row["knowledge"])
    return name


def test_a_known_incident_is_reused_and_nothing_is_generated_unless_the_operator_asks(client):
    generate(client)
    name = make_known(client, anomalies(REPORT))
    for p in host_proposals.load():
        if p["state"] == "proposed":
            host_proposals.close(p["id"], "rejected")
    body = {"observation_start": 600, "observation_minutes": 10, "baseline_end": 600, "use_model": True}
    url = f"/v1/telemetry/systems/{SYSTEM}/generate-scenarios"
    reused = client.post(url, headers=H, json=body).json()
    assert reused["status"] == "known" and reused["catalog"]["match"]["name"] == name
    assert reused["scenarios"] == [] and reused["filed"] == []
    assert [p for p in host_proposals.load() if p["state"] == "proposed"] == []
    anyway = client.post(url, headers=H, json={**body, "use_model": False, "generate_anyway": True}).json()
    assert anyway["status"] == "generated" and anyway["filed"]
    log = catalog_lookups.load()
    assert [(r["state"], r["model_call_skipped"], r["forced_new"]) for r in log][-2:] == \
        [("known", True, False), ("known", False, True)]


def test_pending_approvals_label_each_proposal_on_read(client):
    generate(client)
    items = client.get("/v1/host-proposals").json()["items"]
    assert {p["catalog"]["state"] for p in items} == {"new"}
    first = items[0]
    _, row = known("added-later", first["anomalies"])
    fault_templates.save("added-later", fault_templates.from_host_scenario(first["scenario"]["request"]),
                         environment="host", saved_by="o", knowledge=row["knowledge"])
    relabelled = {p["id"]: p["catalog"] for p in client.get("/v1/host-proposals").json()["items"]}
    assert relabelled[first["id"]]["state"] == "known"
    assert relabelled[first["id"]]["match"]["name"] == "added-later"
    assert "catalog" not in host_proposals.get(first["id"])          # derived on read, never stored


def test_automatic_generation_reuses_a_known_entry_without_calling_the_model(client, monkeypatch):
    from chaosgen.api.routes import host_faults

    generate(client)
    make_known(client, anomalies(REPORT))
    before = len(host_proposals.load())

    def no_model():
        raise AssertionError("the model must not be called for a KNOWN incident")
    monkeypatch.setattr(host_faults, "_provider_factory", no_model)
    reply = REAL_AUTO_GENERATE(SYSTEM, {"report": REPORT, "live_window": {}}, "o")
    asyncio.run(asyncio.sleep(0)) if host_faults._AUTO_TASKS else None
    assert reply["status"] == "known" and not host_faults._AUTO_TASKS
    assert len(host_proposals.load()) == before
    last = client.get(f"/v1/telemetry/systems/{SYSTEM}/auto-generation").json()
    assert last["status"] == "known" and last["catalog"]["state"] == "known"
    assert catalog_lookups.load()[-1]["model_call_skipped"] is True
