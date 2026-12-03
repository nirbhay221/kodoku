"""Links end to end: two raised organs in real worker processes, an approved plan that links them, the
link check, tampering, and pass_link over a real MCP session with a person's confirmation."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import anyio
import pytest

from kodoku import links as L
from kodoku.fuse import Gateway, serve_gateway
from kodoku.judge import plan_sha256
from kodoku.organ_runtime import Store
from kodoku.raising import check_contract, link_end_problems, raised_lock, target_brief

LINK = {"id": "LINK-admission-answers-search", "plain": "A hospital admission answers a missing-person record",
        "from": "hospital", "to": "finder", "carries": "Person", "from_rules": ["HOSPITAL-R-001"],
        "to_rules": ["FINDER-R-001"], "mode": "deterministic", "mode_reason": "exact name match",
        "touches_personal_records": True}
PERSON = {"type": "object", "additionalProperties": False, "required": ["name"],
          "properties": {"name": {"type": "string", "minLength": 1, "maxLength": 40},
                         "ward": {"type": "string", "maxLength": 10}}}

HOSPITAL = {"organ": "hospital", "rules": ["HOSPITAL-R-001"], "baseline": [], "links": [
    {"link": LINK["id"], "side": "from", "carries": "Person", "tool": "list_admissions"}], "tools": [
    {"name": "admit", "description": "admit a patient", "read_only": False, "needs_confirmation": False,
     "rules": ["HOSPITAL-R-001"], "input_schema": {**PERSON}, "output_schema": {"type": "object"}},
    {"name": "list_admissions", "description": "everyone admitted", "read_only": True, "needs_confirmation": False,
     "rules": ["HOSPITAL-R-001"], "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
     "output_schema": {"type": "object", "required": ["records"],
                       "properties": {"records": {"type": "array", "items": PERSON}}}}]}
HOSPITAL_IMPL = '''
def admit(store, *, name, ward=""):
    return {"id": store.put("Admission", {"name": name, "ward": ward})}

def list_admissions(store):
    return {"records": [{"name": a["name"], "ward": a["ward"]} for a in store.all("Admission")]}
'''
FINDER = {"organ": "finder", "rules": ["FINDER-R-001"], "baseline": [], "links": [
    {"link": LINK["id"], "side": "to", "carries": "Person", "tool": "take_person"}], "tools": [
    {"name": "report_missing", "description": "report a missing person", "read_only": False,
     "needs_confirmation": False, "rules": ["FINDER-R-001"],
     "input_schema": {"type": "object", "additionalProperties": False, "required": ["name"],
                      "properties": {"name": {"type": "string", "minLength": 1, "maxLength": 40}}},
     "output_schema": {"type": "object"}},
    {"name": "take_person", "description": "a person seen elsewhere", "read_only": False, "needs_confirmation": True,
     "rules": ["FINDER-R-001"], "input_schema": {"type": "object", "additionalProperties": False, "required": ["record"],
                                                  "properties": {"record": PERSON}},
     "output_schema": {"type": "object", "required": ["matched"], "properties": {"matched": {"type": "boolean"}}}},
    {"name": "missing", "description": "who is still missing", "read_only": True, "needs_confirmation": False,
     "rules": ["FINDER-R-001"], "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
     "output_schema": {"type": "object"}}]}
FINDER_IMPL = '''
def report_missing(store, *, name):
    return {"id": store.put("Missing", {"name": name, "found_in": None})}

def take_person(store, *, record):
    hits = store.find("Missing", name=record["name"], found_in=None)
    for h in hits:
        h["found_in"] = record.get("ward") or "hospital"
        store.put("Missing", h)
    return {"matched": bool(hits)}

def missing(store):
    return {"still_missing": sorted(m["name"] for m in store.all("Missing") if m["found_in"] is None),
            "found": sorted((m["name"], m["found_in"]) for m in store.all("Missing") if m["found_in"])}
'''


def write_target(raise_dir: Path, contract: dict, impl: str, plan_hash: str) -> None:
    d = raise_dir / contract["organ"]
    d.mkdir(parents=True, exist_ok=True)
    (d / "contract.json").write_text(json.dumps(contract), encoding="utf-8")
    (d / "impl.py").write_text(impl, encoding="utf-8")
    (d / "test_organ.py").write_text("# tests\n", encoding="utf-8")
    lock = raised_lock(contract["organ"], contract, impl, "# tests\n", plan_hash, {"mutation_score": 1.0})
    (d / "raised.json").write_text(json.dumps(lock), encoding="utf-8")


def approved_plan(links: list[dict]) -> dict:
    plan = {"schema_version": 2, "jar": "test", "run": "run", "status": "approved", "approval": None,
            "organ_inputs": [], "capabilities": [],
            "organs": [{"organ": o, "fate": "keep", "into": None, "reason": "r", "evidence": ["X"], "lost_rules": []}
                       for o in ("finder", "hospital")],
            "shared_model": {"entities": [{"name": "Person", "standards": [], "no_standard_reason": "r",
                                           "fields": [{"name": "name", "type": "text", "meaning": "m"},
                                                      {"name": "ward", "type": "text", "meaning": "m"}]}],
                             "mappings": [], "unmapped": [], "conflicts": []},
            "links": links, "unlinked": [], "baseline_checks": [], "vulnerabilities": [], "code_security": [],
            "license_notes": [], "decision_records": [], "objections": [], "check_errors": [], "history": []}
    plan["approval"] = {"by": "a person", "at": datetime.now(timezone.utc).isoformat(),
                        "plan_sha256": plan_sha256(plan)}
    return plan


@pytest.fixture
def run(tmp_path):
    r = tmp_path / "run"
    (r / "judge").mkdir(parents=True)
    plan = approved_plan([LINK])
    (r / "judge" / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    write_target(r / "raise", HOSPITAL, HOSPITAL_IMPL, plan_sha256(plan))
    write_target(r / "raise", FINDER, FINDER_IMPL, plan_sha256(plan))
    return r


def test_a_good_link_passes_its_check(run):
    rep = L.check_links(run, samples=25)
    (only,) = rep["links"]
    assert rep["ok"] and only["ok"], only["problems"]
    assert only["samples"] >= 10 and only["accepted"] == only["samples"] and only["misfit"] == only["crashed"] == 0
    assert json.loads((run / "raise" / "links.json").read_text("utf-8"))["ok"] is True


def _relock(run, contract, impl):
    plan = json.loads((run / "judge" / "plan.json").read_text("utf-8"))
    write_target(run / "raise", contract, impl, plan_sha256(plan))


def test_a_to_side_that_needs_more_than_it_is_given_fails(run):
    finder = json.loads(json.dumps(FINDER))
    finder["tools"][1]["input_schema"]["properties"]["record"] = {**PERSON, "required": ["name", "ward"]}
    _relock(run, finder, FINDER_IMPL)
    (r,) = L.check_links(run, samples=25)["links"]
    assert not r["ok"] and "the to side requires ward, which the from side does not always give" in r["problems"]
    assert r["misfit"] > 0  # and the real records prove it: admissions without a ward do not fit
    assert any(p.startswith("does not fit the to side: invalid arguments") for p in r["problems"])


def test_a_to_side_that_crashes_on_some_records_fails(run):
    _relock(run, FINDER, FINDER_IMPL.replace('def take_person(store, *, record):\n',
                                             'def take_person(store, *, record):\n    record["ward"].upper()\n'))
    (r,) = L.check_links(run, samples=25)["links"]
    assert not r["ok"] and r["crashed"] > 0 and any("crashed the to side" in p for p in r["problems"])


def test_a_to_side_that_takes_nothing_fails(run):
    _relock(run, FINDER, FINDER_IMPL.replace('def take_person(store, *, record):\n',
                                             'def take_person(store, *, record):\n    raise ValueError("no")\n'))
    (r,) = L.check_links(run, samples=10)["links"]
    assert not r["ok"] and "the to side took in none of the records" in r["problems"] and r["refused"] > 0


def test_an_end_that_is_missing_or_unlocked_fails(run):
    (run / "raise" / "finder" / "raised.json").unlink()
    (r,) = L.check_links(run, samples=5)["links"]
    assert not r["ok"] and r["problems"][0].startswith("to target finder: not raised")


def test_only_checked_and_unchanged_links_are_servable(run):
    served, refused = L.servable(run)
    assert served == {} and refused == {LINK["id"]: "not checked yet (kodoku links)"}
    L.check_links(run, samples=10)
    served, refused = L.servable(run)
    assert list(served) == [LINK["id"]] and served[LINK["id"]]["to_tool"] == "take_person" and refused == {}
    _relock(run, FINDER, FINDER_IMPL + "\n# changed\n")  # a new, locked version of one end
    served, refused = L.servable(run)
    assert served == {} and "changed after the link was checked" in refused[LINK["id"]]
    (run / "raise" / "finder" / "impl.py").write_text("tampered", encoding="utf-8")  # no new lock at all
    assert "impl changed after it passed Burn" in L.servable(run)[1][LINK["id"]]


def _session(gw, answers):
    import mcp_types as t
    from mcp import Client
    server = serve_gateway(gw)
    asked = []

    async def elicit(ctx, params):
        asked.append(params.message)
        return t.ElicitResult(action="accept", content={"ok": True}) if answers.pop(0) else t.ElicitResult(action="decline")

    async def go(steps):
        out = []
        async with Client(server, elicitation_callback=elicit) as c:
            for name, args in steps:
                r = await c.call_tool(name, args)
                out.append((r.is_error, r.structured_content or "".join(x.text for x in r.content)))
        return out
    return go, asked


def test_pass_link_hands_records_on_after_a_person_says_yes(run):
    L.check_links(run, samples=10)
    live = run / "live"
    live.mkdir()
    gw = Gateway(run / "raise", Store(live / "store.sqlite"), live / "audit.jsonl")
    try:
        assert list(gw.links) == [LINK["id"]]
        gw.organs["finder"].call("report_missing", name="Amina")
        gw.organs["finder"].call("report_missing", name="Joseph")
        gw.organs["hospital"].call("admit", name="Amina", ward="B2")
        go, asked = _session(gw, [False, True])
        res = anyio.run(go, [("list_links", {}), ("pass_link", {"link": LINK["id"]}),
                             ("pass_link", {"link": LINK["id"]}), ("pass_link", {"link": "LINK-nope"})])
        listed, declined, passed, unknown = res
        assert listed[1]["links"][0]["from"] == "hospital"
        assert declined == (True, "not confirmed; nothing was handed on")
        assert passed == (False, {"link": LINK["id"], "given": 1, "taken": 1, "refused": [], "left_for_next_pass": 0})
        assert unknown[0] and "is not served" in unknown[1]
        assert asked and "will hand 1 Person records from hospital to finder" in asked[0]
        assert gw.organs["finder"].call("missing") == {"still_missing": ["Joseph"], "found": [["Amina", "B2"]]}
        audit = [json.loads(x) for x in (live / "audit.jsonl").read_text("utf-8").splitlines()]
        assert [a["outcome"] for a in audit if a["tool"].startswith(LINK["id"])] == ["declined", "ok"]
        assert audit[-1]["tool"] == f"{LINK['id']} finder__take_person" and audit[-1]["argument_keys"] == ["record"]
    finally:
        gw.close()


def test_a_link_with_an_end_not_served_is_refused_by_the_gateway(run):
    L.check_links(run, samples=5)
    (run / "raise" / "hospital" / "impl.py").write_text("tampered", encoding="utf-8")
    gw = Gateway(run / "raise", Store())
    try:
        assert gw.links == {} and "hospital" in gw.refused
        assert "impl changed" in gw.links_refused[LINK["id"]]
    finally:
        gw.close()


# --- Raise: each end gets a tool of the fixed shape -------------------------------------------

def test_target_brief_carries_the_links_of_that_target():
    plan = approved_plan([LINK])
    plan["capabilities"] = [{"id": "CAP-x", "plain": "p", "mode": "deterministic", "mode_reason": "r",
                             "touches_personal_records": False, "overlap": False,
                             "sources": [{"organ": "finder", "rules": ["FINDER-R-001"]}]}]
    dossiers = {"finder": {"rules": [{"id": "FINDER-R-001", "ears": "e"}]}, "hospital": {"rules": []}}
    b = target_brief(plan, dossiers, "finder", ["finder"])
    assert b["links"] == [{"id": LINK["id"], "side": "to", "carries": "Person", "plain": LINK["plain"],
                           "mode": "deterministic", "touches_personal_records": True, "other_target": "hospital"}]
    assert [e["name"] for e in b["entities"]] == ["Person"]  # the carried entity is in view even with no mapping


def _brief(side):
    return {"target": "t", "rules": [{"id": "R-1", "ears": "e"}], "capabilities": [], "baseline_gaps": [],
            "entities": [{"name": "Person", "fields": [{"name": "name"}, {"name": "ward"}]}],
            "links": [{"id": LINK["id"], "side": side, "carries": "Person", "plain": "p", "mode": "deterministic",
                       "touches_personal_records": True, "other_target": "o"}]}


def test_check_contract_requires_one_well_shaped_tool_per_link():
    to_tool = dict(FINDER["tools"][1], rules=["R-1"])
    body = {"tools": [to_tool], "baseline": [], "links": [{"link": LINK["id"], "tool": "take_person"}]}
    assert check_contract(body, _brief("to")) == []
    assert "needs exactly one tool in 'links'" in check_contract(dict(body, links=[]), _brief("to"))[0]
    errs = check_contract(dict(body, tools=[dict(to_tool, needs_confirmation=False)]), _brief("to"))
    assert any("needs_confirmation must be true" in e for e in errs)
    from_tool = dict(HOSPITAL["tools"][1], rules=["R-1"])
    body = {"tools": [from_tool], "baseline": [], "links": [{"link": LINK["id"], "tool": "list_admissions"}]}
    assert check_contract(body, _brief("from")) == []
    assert any("is not a link of this target" in e for e in
               check_contract(dict(body, links=body["links"] + [{"link": "LINK-other", "tool": "list_admissions"}]),
                              _brief("from")))


@pytest.mark.parametrize("side, change, expected", [
    ("from", lambda t: t.update(read_only=False), "read_only must be true"),
    ("from", lambda t: t["input_schema"].update(required=["x"]), "no required input"),
    ("from", lambda t: t["output_schema"].update(required=[]), "required 'records' array"),
    ("from", lambda t: t["output_schema"]["properties"]["records"].update(items={"type": "string"}), "JSON object schema"),
    ("to", lambda t: t.update(read_only=True, needs_confirmation=False), "cannot be read-only"),
    ("to", lambda t: t["input_schema"].update(required=[]), "required 'record' property"),
    ("to", lambda t: t["input_schema"]["properties"]["record"]["properties"].update(age={"type": "integer"}),
     "record fields age are not fields of the shared entity"),
    ("to", lambda t: t["input_schema"]["properties"]["record"].update(required=["name", "eyes"]),
     "required record fields eyes are not properties"),
])
def test_link_end_shapes(side, change, expected):
    tool = json.loads(json.dumps(HOSPITAL["tools"][1] if side == "from" else FINDER["tools"][1]))
    change(tool)
    errs = link_end_problems(side, tool, {"name", "ward"}, True, "w")
    assert any(expected in e for e in errs), errs


# --- command line and Heartbeat ----------------------------------------------------------------

def test_links_command_and_heartbeat_catch_a_broken_hand_off(run, capsys):
    from kodoku.cli import main
    from kodoku.heartbeat import beat
    assert main(["links", str(run), "--samples", "10"]) == 0
    import re
    assert re.search(r"hospital -> finder joined: (\d+) of \1 records taken", capsys.readouterr().out)
    rep = beat(run, None, scan=False)
    assert rep["links"]["outcome"] == "checked" and rep["links"]["ok"]
    _relock(run, FINDER, FINDER_IMPL.replace('def take_person(store, *, record):\n',
                                             'def take_person(store, *, record):\n    raise ValueError("no")\n'))
    assert main(["links", str(run), "--samples", "10"]) == 1
    assert "broken" in capsys.readouterr().out
    rep = beat(run, None, scan=False)
    assert rep["ok"] is False and rep["links"]["ok"] is False


def test_heartbeat_without_a_plan_skips_links(tmp_path):
    from kodoku.heartbeat import check_links_beat
    assert check_links_beat(tmp_path) == {"ok": True, "outcome": "skipped", "detail": "no plan in this run", "links": []}


def test_a_yes_covers_only_the_records_the_person_saw(run):
    """If new records arrive between the question and the answer, the person is asked again."""
    L.check_links(run, samples=5)
    live = run / "live"
    live.mkdir()
    gw = Gateway(run / "raise", Store(live / "store.sqlite"), live / "audit.jsonl")
    try:
        gw.organs["finder"].call("report_missing", name="Amina")
        gw.organs["finder"].call("report_missing", name="Joseph")
        gw.organs["hospital"].call("admit", name="Amina", ward="B2")
        go, asked = _session(gw, [True, True])
        first = {"n": 0}
        real = gw.organs["hospital"].call

        def admit_during_question(*a, **k):  # a second admission lands while the person is deciding
            if a and a[0] == "list_admissions":
                first["n"] += 1
                if first["n"] == 2:
                    real("admit", name="Joseph", ward="C1")
            return real(*a, **k)
        gw.organs["hospital"].call = admit_during_question
        ((err, out),) = anyio.run(go, [("pass_link", {"link": LINK["id"]})])
        assert len(asked) == 2 and "1 Person records" in asked[0] and "2 Person records" in asked[1]
        assert not err and out["given"] == 2 and out["taken"] == 2
    finally:
        gw.close()


def test_a_record_shape_nothing_can_fill_is_a_problem_not_a_crash(run):
    hospital = json.loads(json.dumps(HOSPITAL))
    hospital["tools"][1]["output_schema"]["properties"]["records"]["items"] = {
        "type": "object", "required": ["name"], "properties": {"name": {"type": "string", "minLength": 5, "maxLength": 2}}}
    _relock(run, hospital, HOSPITAL_IMPL)
    (r,) = L.check_links(run, samples=5)["links"]
    assert not r["ok"] and any("cannot be generated" in p or "could be generated" in p for p in r["problems"])


def test_a_to_tool_that_needs_confirmation_is_confirmed_even_on_a_plain_link(run):
    plan = approved_plan([dict(LINK, touches_personal_records=False)])  # the link itself needs no yes
    (run / "judge" / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    _relock(run, HOSPITAL, HOSPITAL_IMPL)
    _relock(run, FINDER, FINDER_IMPL)
    L.check_links(run, samples=5)
    gw = Gateway(run / "raise", Store())
    try:
        assert not L.link_needs_confirmation(gw.links[LINK["id"]])
        assert gw.organs["finder"].tools["take_person"]["needs_confirmation"] is True
        gw.organs["hospital"].call("admit", name="Amina", ward="B2")
        go, asked = _session(gw, [False])
        ((err, out),) = anyio.run(go, [("pass_link", {"link": LINK["id"]})])
        assert len(asked) == 1 and err and out == "not confirmed; nothing was handed on"
    finally:
        gw.close()


def test_pass_link_refuses_when_the_audit_log_is_broken_and_reports_a_failing_from_side(run):
    L.check_links(run, samples=5)
    live = run / "live"
    live.mkdir()
    (live / "audit.jsonl").write_text('{"not": "a chained line"}\n', encoding="utf-8")
    gw = Gateway(run / "raise", Store(live / "store.sqlite"), live / "audit.jsonl")
    try:
        go, _ = _session(gw, [])
        ((err, out),) = anyio.run(go, [("pass_link", {"link": LINK["id"]})])
        assert err and out.startswith("refused: audit log broken")
    finally:
        gw.close()
    (live / "audit.jsonl").unlink()
    gw = Gateway(run / "raise", Store(live / "store2.sqlite"), live / "audit.jsonl")
    try:
        go, _ = _session(gw, [])
        ((err, out),) = anyio.run(go, [("pass_link", {"link": LINK["id"]})])
        assert not err and out == {"link": LINK["id"], "given": 0, "taken": 0, "refused": [], "note": "nothing to hand on"}

        def broken(name, /, **a):
            raise RuntimeError("list_admissions broke its output schema")
        gw.organs["hospital"].call = broken
        ((err, out),) = anyio.run(go, [("pass_link", {"link": LINK["id"]})])
        assert err and out.startswith("hospital could not give its records")
    finally:
        gw.close()


def test_crash_examples_are_capped(run):
    _relock(run, FINDER, FINDER_IMPL.replace('def take_person(store, *, record):\n',
                                             'def take_person(store, *, record):\n    record["ward"].upper()\n'))
    (r,) = L.check_links(run, samples=25)["links"]
    assert r["crashed"] > 3 and sum("crashed the to side:" in p for p in r["problems"]) == 3


# --- one call is all or nothing, and one store serves every part --------------------------------

def _organ(tmp_path, impl, store, **tool):
    from kodoku.isolation import make_worker
    from kodoku.organ_runtime import Organ
    (tmp_path / "impl.py").write_text(impl, encoding="utf-8")
    t = {"name": "go", "description": "d", "read_only": False, "needs_confirmation": False, "rules": [],
         "input_schema": {"type": "object"}, "output_schema": {"type": "object", "required": ["ok"]}, **tool}
    return Organ({"organ": "x", "tools": [t]}, make_worker(tmp_path / "impl.py", store, call_timeout=5), store)


@pytest.mark.parametrize("end", ['raise ValueError("refused")', 'raise KeyError("x")', "return {}", "while True: pass"])
def test_a_call_that_does_not_finish_well_changes_nothing(tmp_path, end):
    store = Store()
    store.put("P", {"id": "kept", "n": 1})
    before = store.snapshot()
    o = _organ(tmp_path, "def go(store):\n    store.put('P', {'id': 'new'})\n    store.delete('P', 'kept')\n"
                         "    assert [r['id'] for r in store.all('P')] == ['new'] and store.get('P', 'kept') is None\n"
                         f"    {end}\n", store)
    try:
        with pytest.raises(Exception):
            o.call("go")
        assert store.snapshot() == before
    finally:
        o.impl.close()


def test_a_read_only_tool_cannot_write(tmp_path):
    store = Store()
    o = _organ(tmp_path, "def go(store):\n    store.put('P', {'id': 'sneaky'})\n    return {'ok': 1}\n", store, read_only=True)
    try:
        with pytest.raises(Exception, match="read_only"):
            o.call("go")
        assert store.snapshot() == []
    finally:
        o.impl.close()


def test_records_changed_by_another_process_during_a_call_are_not_overwritten(tmp_path):
    from kodoku.organ_runtime import Rejected, Txn
    a, b = Store(tmp_path / "s.sqlite"), Store(tmp_path / "s.sqlite")
    a.put("P", {"id": "1", "n": 0})
    t = Txn(a)
    r = t.get("P", "1")
    b.put("P", {"id": "1", "n": 5})  # someone else, meanwhile
    t.put("P", {**r, "n": r["n"] + 1})
    with pytest.raises(Rejected, match="changed while this ran"):
        t.commit()
    assert a.get("P", "1")["n"] == 5


def test_a_hand_off_that_creates_twice_or_breaks_on_the_shared_store_fails_its_check(run):
    twice = FINDER_IMPL.replace('    hits = store.find(', '    store.put("Seen", dict(record))\n    hits = store.find(')
    _relock(run, FINDER, twice)
    (r,) = L.check_links(run, samples=10)["links"]
    assert not r["ok"] and any("creates it twice" in p for p in r["problems"])
    clash = FINDER_IMPL.replace('    hits = store.find(', '    [p["found_in"] for p in store.all("Person")]\n    hits = store.find(')
    _relock(run, FINDER, clash)  # fine alone; breaks once the other part's Person records are in the same store
    (r,) = L.check_links(run, samples=10)["links"]
    assert not r["ok"] and any("on one shared store the to side crashes" in p for p in r["problems"])
    assert r["crashed"] == 0


def test_every_record_gets_its_turn_and_a_late_report_is_still_matched(run, monkeypatch):
    import kodoku.fuse as F
    monkeypatch.setattr(F, "MAX_PASS", 2)
    L.check_links(run, samples=5)
    gw = Gateway(run / "raise", Store())
    try:
        for n in ("Ana", "Ben", "Cho", "Dia", "Eli"):
            gw.organs["hospital"].call("admit", name=n, ward="B")
            gw.organs["finder"].call("report_missing", name=n)
        gw.organs["hospital"].call("admit", name="Late", ward="C")
        go, asked = _session(gw, [True] * 9)
        out = anyio.run(go, [("pass_link", {"link": LINK["id"]})] * 3)
        assert [o[1]["left_for_next_pass"] for o in out] == [4, 2, 0]
        assert gw.organs["finder"].call("missing")["still_missing"] == []
        assert all(f'"{n}"' in "".join(asked) for n in ("Ana", "Ben", "Cho", "Dia", "Eli", "Late"))  # shown, not counted
        gw.organs["finder"].call("report_missing", name="Late")  # reported after the admission was handed on
        anyio.run(go, [("pass_link", {"link": LINK["id"]})] * 3)
        assert gw.organs["finder"].call("missing")["still_missing"] == []
    finally:
        gw.close()


def test_every_change_is_confirmed_in_full_and_hidden_text_is_shown(run):
    gw = Gateway(run / "raise", Store())
    try:
        go, asked = _session(gw, [False])
        tricky = "Ana‮\u009b2K" + "x" * 30
        call = ("call_tool", {"name": "finder__report_missing", "arguments": {"name": tricky}})
        ((err, _),) = anyio.run(go, [call])  # the contract says no confirmation; the gateway asks anyway
        assert err and "\\u202e\\u009b" in asked[0] and "x" * 30 in asked[0] and "‮" not in asked[0]
        gw.organs["finder"].tools["report_missing"]["input_schema"]["properties"]["name"]["maxLength"] = 99999
        go, asked = _session(gw, [True])
        ((err, out),) = anyio.run(go, [("call_tool", {"name": "finder__report_missing", "arguments": {"name": "y" * 9000}})])
        assert err and "too long to show a person in full" in out and asked == []
        assert gw.organs["finder"].call("missing")["still_missing"] == []
    finally:
        gw.close()


def test_organs_raised_for_another_plan_or_with_a_broken_lock_are_not_served(run):
    plan = approved_plan([dict(LINK, plain="a person approved a different plan since")])
    (run / "judge" / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    gw = Gateway(run / "raise", Store())
    assert gw.organs == {} and "another plan" in gw.refused["finder"]
    gw.close()
    (run / "raise" / "finder" / "raised.json").write_text("{broken", encoding="utf-8")
    gw = Gateway(run / "raise", Store())
    assert "unreadable" in gw.refused["finder"]
    gw.close()


def test_a_change_to_no_ones_data_runs_without_asking_and_is_audited(run, monkeypatch):
    from kodoku import fuse
    from kodoku.fuse import asks_a_person, personal_fields
    room = {"read_only": False, "needs_confirmation": False, "input_schema": {"type": "object", "properties": {
        "ward": {"type": "string"}, "beds": {"type": "integer"}, "location_name": {"type": "string"}}}}
    assert personal_fields(room) == [] and not asks_a_person(room)
    # whatever the marks say, a person's own data is asked about: by name, nested, camelCase too
    for fields in ({"name": {}}, {"record": {"type": "object", "properties": {"dateOfBirth": {}}}},
                   {"items": {"type": "array", "items": {"properties": {"reporter_phone": {}}}}}):
        assert asks_a_person(dict(room, input_schema={"properties": fields}))
    assert not asks_a_person(dict(room, read_only=True, input_schema={"properties": {"name": {}}}))
    # through the gateway: a change no rule says a person decides runs at once, and is audited
    monkeypatch.setattr(fuse, "asks_a_person", lambda tool: False)
    live = run / "live"
    live.mkdir()
    gw = Gateway(run / "raise", Store(live / "store.sqlite"), live / "audit.jsonl")
    try:
        go, asked = _session(gw, [])
        ((err, _),) = anyio.run(go, [("call_tool", {"name": "hospital__admit", "arguments": {"name": "Amina"}})])
        assert not err and asked == [] and len(gw.store.all("Admission")) == 1
        assert '"tool": "hospital__admit"' in (live / "audit.jsonl").read_text(encoding="utf-8")
    finally:
        gw.close()


def test_a_question_a_model_answers_asks_about_every_change_and_passes_no_link(run, monkeypatch):
    import mcp_types as t
    from mcp import Client
    from kodoku import fuse
    monkeypatch.setattr(fuse, "asks_a_person", lambda tool: False)
    L.check_links(run, samples=5)
    gw = Gateway(run / "raise", Store())
    asked = []

    async def elicit(ctx, params):
        asked.append(params.message)
        return t.ElicitResult(action="decline")

    async def go():
        async with Client(serve_gateway(gw, ask_every_change=True), elicitation_callback=elicit) as c:
            a = await c.call_tool("call_tool", {"name": "hospital__admit", "arguments": {"name": "Amina"}})
            b = await c.call_tool("pass_link", {"link": LINK["id"]})
            return a, b
    try:
        a, b = anyio.run(go)
        assert a.is_error and len(asked) == 1 and gw.store.all("Admission") == []
        assert b.is_error and "not from a question" in b.content[0].text
    finally:
        gw.close()
