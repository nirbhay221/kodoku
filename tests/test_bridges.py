"""Bridges: links planned after Burn between parts that passed, through tools they already have."""
from __future__ import annotations

import copy
import json

import anyio

from kodoku import bridges as B
from kodoku import links as L
from kodoku.fuse import Gateway
from kodoku.judge import plan_sha256
from kodoku.llm import ScriptedModel, tool_turn
from kodoku.organ_runtime import Store
from test_links import FINDER, HOSPITAL, _session, run  # noqa: F401 - run is the two-part fixture

BRIDGE = {"id": "BRIDGE-admission-to-finder", "from": "hospital", "from_tool": "list_admissions",
          "from_key": "records", "to": "finder", "to_tool": "take_person", "carries": "Person",
          "mode": "deterministic", "touches_personal_records": True,
          "plain": "an admission answers a missing-person report",
          "mapping": {"name": {"from": "name"}, "ward": {"template": "ward {ward}"}}}


def _plan_sha(run):
    return plan_sha256(json.loads((run / "judge" / "plan.json").read_text("utf-8")))


def _approve(run, bridges):
    B.save_proposal(run, bridges, _plan_sha(run), [])
    B.approve(run, "a person")


def _without_planned_links(run):
    """The same two parts, with the planned link gone: what a jar looks like when a planned end failed."""
    plan = json.loads((run / "judge" / "plan.json").read_text("utf-8"))
    plan["links"] = []
    plan["approval"]["plan_sha256"] = plan_sha256(plan)
    (run / "judge" / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    from test_links import FINDER_IMPL, HOSPITAL_IMPL, write_target
    write_target(run / "raise", HOSPITAL, HOSPITAL_IMPL, plan_sha256(plan))
    write_target(run / "raise", FINDER, FINDER_IMPL, plan_sha256(plan))


def test_a_bridge_passes_its_check_and_is_served_after_a_person_approves(run):  # noqa: F811
    _without_planned_links(run)
    assert L.plan_links(run) == []  # proposed but not approved: nothing
    B.save_proposal(run, [BRIDGE], _plan_sha(run), [])
    assert L.plan_links(run) == []
    B.approve(run, "a person")
    rep = L.check_links(run, samples=20)
    (only,) = rep["links"]
    assert only["ok"], only["problems"]
    assert only["accepted"] == only["samples"] >= 10
    served, refused = L.servable(run)
    assert list(served) == [BRIDGE["id"]] and served[BRIDGE["id"]]["to_tool"] == "take_person"


def test_pass_link_hands_on_what_the_mapping_makes(run):  # noqa: F811
    _without_planned_links(run)
    _approve(run, [BRIDGE])
    L.check_links(run, samples=10)
    live = run / "live"
    live.mkdir()
    gw = Gateway(run / "raise", Store(live / "store.sqlite"), live / "audit.jsonl")
    try:
        gw.organs["finder"].call("report_missing", name="Amina")
        gw.organs["hospital"].call("admit", name="Amina", ward="B2")
        go, asked = _session(gw, [True])
        (passed,) = anyio.run(go, [("pass_link", {"link": BRIDGE["id"]})])
        assert passed == (False, {"link": BRIDGE["id"], "given": 1, "taken": 1, "refused": [], "left_for_next_pass": 0})
        assert '"ward": "ward B2"' in asked[0]  # the person sees the record as the mapping made it
        assert gw.organs["finder"].call("missing")["found"] == [["Amina", "ward B2"]]
    finally:
        gw.close()


def test_a_bridge_changed_after_approval_or_made_for_another_plan_is_not_served(run):  # noqa: F811
    _without_planned_links(run)
    _approve(run, [BRIDGE])
    path = B.relink_path(run)
    body = json.loads(path.read_text("utf-8"))
    body["bridges"][0]["mapping"]["name"] = {"const": "anyone"}
    path.write_text(json.dumps(body), encoding="utf-8")
    assert L.plan_links(run) == []
    _approve(run, [BRIDGE])
    body = json.loads(path.read_text("utf-8"))
    body["plan_sha256"] = body["approval"]["plan_sha256"] = "0" * 64
    path.write_text(json.dumps(body), encoding="utf-8")
    assert L.plan_links(run) == []


def test_code_finds_what_is_wrong_with_a_bridge():
    contracts = {"hospital": HOSPITAL, "finder": FINDER}
    assert B.bridge_problems(BRIDGE, contracts) == []

    def problems(**change):
        b = copy.deepcopy(BRIDGE)
        for k, v in change.items():
            b[k] = v
        return " | ".join(B.bridge_problems(b, contracts))

    assert "changes records; the from side must only read" in problems(from_tool="admit")
    assert "returns no list 'admissions'" in problems(from_key="admissions")
    assert "requires name, which the mapping does not make" in problems(mapping={"ward": {"from": "ward"}})
    assert "ward is not always given" in problems(mapping={"name": {"from": "ward"}})
    assert "records lack: room" in problems(mapping={"name": {"from": "name"}, "ward": {"template": "{room}"}})
    assert "takes no field age" in problems(mapping={"name": {"from": "name"}, "age": {"from": "name"}})
    assert "mode must be ai-assisted" in problems(mapping={"name": {"from": "name"},
                                                           "ward": {"extract": {"from": "name", "what": "the ward"}}})
    assert "cannot make a required field" in problems(
        mode="ai-assisted with human confirmation", mapping={"name": {"extract": {"from": "ward", "what": "a name"}}})
    assert "is not raised" in problems(to="morgue")
    assert "must look like BRIDGE" in problems(id="LINK-x")


def test_values_are_fitted_to_the_to_side():
    takes = {"required": ["name"], "properties": {"name": {"type": "string", "maxLength": 5},
                                                  "date": {"type": "string", "pattern": "^[0-9]{4}$"}}}
    m = {"name": {"from": "n"}, "date": {"from": "d"}}
    assert B.apply(m, {"n": "Josephine", "d": "1999"}, takes) == {"name": "Josep", "date": "1999"}
    assert B.apply(m, {"n": "Ana", "d": "last year"}, takes) == {"name": "Ana"}  # an optional misfit is left out
    assert B.apply(m, {"d": "1999"}, takes) == {"date": "1999"}  # a missing required one is left for the to side


def test_one_part_on_every_link_is_a_single_point_of_failure():
    links = [{"from": "hub", "to": p} for p in ("a", "b", "c")]
    assert B.hub_problems(links, ["hub", "a", "b", "c"])[0].startswith("every link has hub at one end")
    triangle = [{"from": "a", "to": "b"}, {"from": "b", "to": "c"}, {"from": "c", "to": "a"}]
    assert B.hub_problems(triangle, ["a", "b", "c"]) == []
    assert B.survival(triangle, ["a", "b", "c"]) == {"a": 1, "b": 1, "c": 1}


def test_a_model_extracts_only_words_that_are_in_the_text():
    b = {**BRIDGE, "mode": "ai-assisted with human confirmation",
         "mapping": {"name": {"extract": {"from": "body", "what": "the missing person's name"}}}}
    recs = [{"body": "Missing: Ana Pierre, last seen at the market"}, {"body": "Shelter 4 has beds"}]
    model = ScriptedModel([tool_turn(("submit_extractions", {"records": [
        {"index": 0, "name": "Ana  Pierre"}, {"index": 1, "name": "Joseph"}]}))])
    assert B.extract(model, b, recs) == [{"name": "Ana Pierre"}, {}]  # Joseph is not in the text: thrown away
    assert "Ana Pierre" in json.dumps(model.calls[0]["messages"])
    assert B.extract(ScriptedModel([]), b, recs) == [{}, {}]  # a model that fails extracts nothing


def test_relink_proposes_checks_and_sends_back_until_bridges_pass(run):  # noqa: F811
    _without_planned_links(run)
    model = ScriptedModel([tool_turn(("submit_bridges", {"bridges": [{**BRIDGE, "mapping": {"name": {"from": "nobody"}}}],
                                                         "unbridged": []})),
                           tool_turn(("submit_bridges", {"bridges": [BRIDGE], "unbridged": []}))])
    out = B.propose(model, run)
    assert [b["id"] for b in out["bridges"]] == [BRIDGE["id"]]
    assert "records have no field nobody" in json.dumps(model.calls[1]["messages"])
    body = json.loads(B.relink_path(run).read_text("utf-8"))
    assert body["status"] == "waiting for a person" and L.plan_links(run) == []


def test_relink_sends_back_a_part_left_on_no_bridge_without_a_reason(run):  # noqa: F811
    _without_planned_links(run)
    r = "list_admissions to take_person would match every admission, wanted or not"
    model = ScriptedModel([tool_turn(("submit_bridges", {"bridges": [], "unbridged": []})),
                           tool_turn(("submit_bridges", {"bridges": [], "unbridged": [
                               {"part": "finder", "reason": "no"}, {"part": "hospital", "reason": r}]})),
                           tool_turn(("submit_bridges", {"bridges": [], "unbridged": [
                               {"part": "finder", "reason": r}, {"part": "hospital", "reason": r}]}))])
    out = B.propose(model, run)
    assert "finder is on no bridge" in json.dumps(model.calls[1]["messages"])
    assert "does not say why none of its tools take_person can be an end" in json.dumps(model.calls[2]["messages"])
    assert out["bridges"] == [] and f"hospital has no bridge: {r}" in out["notes"]


def test_a_confirmed_pass_hands_on_what_was_shown_even_if_the_model_would_answer_differently():
    b = {**BRIDGE, "mode": "ai-assisted with human confirmation",
         "mapping": {"name": {"extract": {"from": "body", "what": "the missing person's name"}}}}
    recs = [{"body": "Missing: Ana Pierre and Joseph Pierre"}]
    cache = {}
    first = ScriptedModel([tool_turn(("submit_extractions", {"records": [{"index": 0, "name": "Ana Pierre"}]}))])
    second = ScriptedModel([tool_turn(("submit_extractions", {"records": [{"index": 0, "name": "Joseph Pierre"}]}))])
    assert B.extract(first, b, recs, cache=cache) == [{"name": "Ana Pierre"}]
    assert B.extract(second, b, recs, cache=cache) == [{"name": "Ana Pierre"}] and second.calls == []
    new = [{"body": "Missing: Joseph Pierre"}]  # a record not seen before is asked about
    assert B.extract(second, b, new, cache=cache) == [{"name": "Joseph Pierre"}]


def test_a_failed_extraction_is_not_remembered():
    b = {**BRIDGE, "mode": "ai-assisted with human confirmation",
         "mapping": {"name": {"extract": {"from": "body", "what": "a name"}}}}
    recs, cache = [{"body": "Missing: Ana Pierre"}], {}
    assert B.extract(ScriptedModel([]), b, recs, cache=cache) == [{}] and cache == {}
    ok = ScriptedModel([tool_turn(("submit_extractions", {"records": [{"index": 0, "name": "Ana Pierre"}]}))])
    assert B.extract(ok, b, recs, cache=cache) == [{"name": "Ana Pierre"}]


def test_only_records_the_bridge_is_for_are_handed_on(run):  # noqa: F811
    _without_planned_links(run)
    b = {**BRIDGE, "only_when": {"field": "name", "any": ["amina", "joseph k"]}}
    assert B.belongs(b, {"name": "AMINA Diallo"}) and B.belongs(b, {"name": "Joseph K"})
    assert not B.belongs(b, {"name": "Aminata"}) and not B.belongs(b, {"name": "Joseph"})
    _approve(run, [b])
    assert L.check_links(run, samples=10)["links"][0]["ok"]
    live = run / "live"
    live.mkdir()
    gw = Gateway(run / "raise", Store(live / "store.sqlite"), live / "audit.jsonl")
    try:
        gw.organs["finder"].call("report_missing", name="Amina")
        gw.organs["hospital"].call("admit", name="Amina", ward="B2")
        gw.organs["hospital"].call("admit", name="Bed count", ward="B3")
        go, asked = _session(gw, [True])
        (passed,) = anyio.run(go, [("pass_link", {"link": b["id"]})])
        assert passed[1]["given"] == 1 and passed[1]["not_for_this_link"] == 1
        assert "Bed count" not in asked[0]
    finally:
        gw.close()


def test_a_wrong_only_when_is_found_by_code():
    contracts = {"hospital": HOSPITAL, "finder": FINDER}
    assert "no text field body" in " ".join(B.bridge_problems({**BRIDGE, "only_when": {"field": "body", "any": ["x1"]}}, contracts))
    assert "1 to 20 words" in " ".join(B.bridge_problems({**BRIDGE, "only_when": {"field": "name", "any": []}}, contracts))
    assert "needs field" in " ".join(B.bridge_problems({**BRIDGE, "only_when": {"name": "x"}}, contracts))


def test_an_ai_bridge_must_keep_the_words_it_reads():
    contracts = {"hospital": HOSPITAL, "finder": FINDER}
    ai = {**BRIDGE, "mode": "ai-assisted with human confirmation",
          "mapping": {"name": {"from": "name"}, "ward": {"extract": {"from": "ward", "what": "the ward"}}}}
    assert "no field keeps it: copy ward" in " ".join(B.bridge_problems(ai, contracts))
    ai["mapping"]["ward"] = {"extract": {"from": "name", "what": "a ward named in it"}}  # reads name, which is kept
    assert B.bridge_problems(ai, contracts) == []
