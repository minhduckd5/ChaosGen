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
    _, row = known("added-later", first["incident_anomalies"])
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


# --- item 4: what the Catalog knows goes to the model as hints (at most 5 of each), never to the rule fallback ---

def entry_with_stages(name, found, relation_signals):
    kind, row = known(name, relation_signals)
    row["stages"] = [{"steps": [{"slot": "A", "fault": "cpu", "dose": 30, "seconds": 60}]}]
    row["knowledge"]["run_result"]["residual_risk"] = f"{name}: accepted"
    return kind, row


def test_hints_are_closest_first_at_most_five_and_fewer_when_fewer_relate():
    both = LATENCY + ERRORS
    entries = [entry_with_stages(f"part-{i}", both, LATENCY) for i in range(6)] + \
              [entry_with_stages("wide", both, both + CPU), entry_with_stages("shares", both, LATENCY + CPU)]
    catalog = index(*entries)
    found = catalog_lookup.lookup("host", both, [SYSTEM], catalog)
    given = catalog_lookup.hints(found, SYSTEM, catalog)
    assert len(given["catalog_hints"]) == 5 and {h["relation"] for h in given["catalog_hints"]} == {"covers_part"}
    assert given["catalog_hints"][0]["stages"] == [[{"fault": "cpu", "dose": 30, "seconds": 60}]]   # no slot, no unit
    assert given["catalog_hints"][0]["residual_risk"].endswith("accepted")
    few = index(entry_with_stages("shares", both, LATENCY + CPU), entry_with_stages("wide", both, both + CPU))
    names = [h["name"] for h in catalog_lookup.hints(catalog_lookup.lookup("host", both, [SYSTEM], few), SYSTEM, few)["catalog_hints"]]
    assert names == ["wide", "shares"]                                   # 2 relate, 2 are given; extra fault before shared
    assert catalog_lookup.hints(look(both), SYSTEM, index()) == {"catalog_hints": [], "recent_rejections": []}


def test_hints_reach_the_model_only_and_the_result_says_which_were_given():
    from tests.test_host_scenario_generator import REAL, FakeProvider
    from tests.test_host_scenario import two_hosts
    from chaosgen.evaluation import host_scenario_generator as gen

    given = {"catalog_hints": [{"name": "part-0", "stages": []}],
             "recent_rejections": [{"id": "rej-proposal-1", "name": "x", "reason": "too wide"}]}
    provider = FakeProvider({"scenarios": [REAL]})
    out = gen.generate(REPORT, two_hosts(), provider_factory=lambda: provider, hints=given)
    sent = provider.calls[0][1]
    assert '"catalog_hints"' in sent and '"too wide"' in sent and "recent_rejections" in provider.calls[0][0]
    assert "rej-proposal-1" not in sent                                  # the id is recorded, never sent
    assert out["hints"] == {"entries": ["part-0"], "rejections": 1, "rejection_ids": ["rej-proposal-1"]}
    assert given["recent_rejections"][0]["id"] == "rej-proposal-1"       # the caller's hints are not mutated
    rules = gen.generate(REPORT, two_hosts(), hints=given)               # no model: the rule draft gets no hints
    assert rules["source"] == "fallback" and rules["hints"] is None
    assert gen.generate(REPORT, two_hosts(), provider_factory=lambda: FakeProvider({"scenarios": [REAL]}))["hints"] is None


def test_a_reject_reason_is_kept_and_the_next_model_generation_is_told(client, monkeypatch):
    from chaosgen.api.routes import host_faults
    from tests.test_host_scenario_generator import CPU, FakeProvider, scenario

    generate(client)
    first, second = client.get("/v1/host-proposals").json()["items"]
    assert client.post(f"/v1/host-proposals/{first['id']}/reject", headers=H,
                       json={"reason": "  crash on the database host is too wide  "}).json() == {"rejected": True}
    assert client.post(f"/v1/host-proposals/{second['id']}/reject", headers=H).json() == {"rejected": True}  # no body
    assert host_proposals.get(first["id"])["reject_reason"] == "crash on the database host is too wide"
    assert host_proposals.get(second["id"])["reject_reason"] is None
    provider = FakeProvider({"scenarios": [scenario("cpu-spike", "per_anomaly", [CPU],
                                                    [[{"unit": "frontend-host", "fault": "cpu", "dose": 10, "seconds": 60}]])]})
    monkeypatch.setattr(host_faults, "_provider_factory", lambda: provider)
    monkeypatch.setattr(host_faults, "_model_name", lambda: "synthetic-model")
    out = client.post(f"/v1/telemetry/systems/{SYSTEM}/generate-scenarios", headers=H, json={
        "observation_start": 600, "observation_minutes": 10, "baseline_end": 600, "use_model": True}).json()
    assert "crash on the database host is too wide" in provider.calls[0][1]
    assert out["hints"]["rejections"] == 2
    assert sorted(out["hints"]["rejection_ids"]) == sorted([first["id"], second["id"]])
    assert first["id"] not in provider.calls[0][1]
    filed = [p for p in host_proposals.load() if p["id"] in out["filed"]]
    assert filed and all(p["hints"] == out["hints"] for p in filed)


def test_an_experiment_that_explains_part_of_its_incident_is_keyed_on_the_whole_incident():
    incident = LATENCY + ERRORS + CPU
    filed = host_proposals.file(SYSTEM, {"anomalies": incident, "scenarios": [
        {"content_id": "c" * 64, "explains": [CPU[0]["id"]], "name": "cpu-only"}]}, {}, created_by="o", trigger="manual")[0]
    assert [a["id"] for a in filed["anomalies"]] == [CPU[0]["id"]]
    assert ck.incident_anomalies(filed) == incident
    sig = ck.signature("host", "unknown", ck.incident_anomalies(filed), [], explained=filed["anomalies"])
    assert sig["signals"] == sorted(catalog_lookup.signals_of(incident)) and sig["explained_ids"] == [CPU[0]["id"]]
    kind, row = known("cpu-only", incident)
    row["knowledge"]["signature"] = sig
    assert look(incident, (kind, row))["state"] == "known"          # the same incident recurring is reused
    assert look(CPU, (kind, row))["state"] == "new"                 # the explained part alone is another incident


def test_a_proposal_filed_before_the_incident_was_kept_falls_back_to_what_it_explains():
    assert ck.incident_anomalies({"anomalies": CPU}) == CPU and ck.incident_anomalies(None) == []
