"""Raise, Burn, Fuse, Live and Heartbeat, end to end with a scripted model (no network, no cost)."""

import copy
import json
import re
import shutil

import anyio
import pytest
import yaml

from kodoku import raising
from kodoku.burn import burn, mutants, null_impl, rule_of_test, check_tests
from kodoku.fuse import Gateway, open_app, serve_gateway
from kodoku.heartbeat import PINS, beat, write_ci
from kodoku.judge import answer_judge, run_judge
from kodoku.live import ask
from kodoku.agent import Budget
from kodoku.llm import ScriptedModel, tool_turn
from kodoku.organ_runtime import (
    ALLOWED_IMPORTS, Organ, Rejected, Store, code_problems, load_impl, signature_problems,
)
from kodoku.raising import RaiseError, check_contract, run_raise, target_brief, verify_lock

from test_judge import BASELINE_MD, DOSSIERS, _write_json, judge_script

# --- the "people" target: finder and hospital fused ----------------------------------------

NAME = {"type": "string", "minLength": 1, "maxLength": 200}
CONTRACT = {
    "tools": [
        {"name": "admit_patient", "description": "Record a hospital admission: name and ward.", "read_only": False,
         "needs_confirmation": True, "rules": ["HOSPITAL-R-001"],
         "input_schema": {"type": "object", "properties": {"name": NAME, "ward": {"type": "string", "minLength": 1, "maxLength": 40}},
                          "required": ["name", "ward"], "additionalProperties": False},
         "output_schema": {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]}},
        {"name": "report_missing", "description": "Report a missing person; merges with a matching record.",
         "read_only": False, "needs_confirmation": True, "rules": ["FINDER-R-001"],
         "input_schema": {"type": "object", "properties": {"name": NAME}, "required": ["name"], "additionalProperties": False},
         "output_schema": {"type": "object", "properties": {"id": {"type": "string"}, "merged": {"type": "boolean"}},
                           "required": ["id", "merged"]}},
        {"name": "find_person", "description": "Find people whose name contains the text.", "read_only": True,
         "needs_confirmation": False, "rules": [],
         "input_schema": {"type": "object", "properties": {"name": NAME}, "required": ["name"], "additionalProperties": False},
         "output_schema": {"type": "object", "properties": {"people": {"type": "array"}}, "required": ["people"]}},
    ],
    "baseline": [{"baseline_rule": "BL-01", "how": "the gateway sits behind OIDC sign-in"},
                 {"baseline_rule": "BL-02", "how": "the store file lives on an encrypted volume"}],
}

IMPL = '''"""People: missing-person reports and hospital admissions, fused."""


def _key(name):
    return " ".join(name.split()).casefold()


def admit_patient(store, *, name, ward):
    name = name.strip()
    if not name:
        raise ValueError("name must not be blank")
    return {"id": store.put("Person", {"name": name, "ward": ward.strip(), "admitted": True})}


def report_missing(store, *, name):
    for p in store.all("Person"):
        if _key(p["name"]) == _key(name):
            return {"id": p["id"], "merged": True}
    return {"id": store.put("Person", {"name": name.strip(), "ward": None, "admitted": False}), "merged": False}


def find_person(store, *, name):
    k = _key(name)
    return {"people": [{"id": p["id"], "name": p["name"], "ward": p["ward"]} for p in store.all("Person") if k in _key(p["name"])]}
'''

BUGGY_IMPL = IMPL.replace('return {"id": p["id"], "merged": True}', 'pass')

TESTS = '''import pytest
from hypothesis import given, strategies as st

from harness import Rejected, new_organ

names = st.text(st.characters(categories=["L"]), min_size=1, max_size=20)


@given(names, names)
def test_hospital_r_001_admission_keeps_name_and_ward(name, ward):
    organ = new_organ()
    pid = organ.call("admit_patient", name=name, ward=ward)["id"]
    assert {"id": pid, "name": name, "ward": ward} in organ.call("find_person", name=name)["people"]


@given(st.text(" ", min_size=1, max_size=5))
def test_hospital_r_001_blank_name_is_refused(blank):
    with pytest.raises(Rejected):
        new_organ().call("admit_patient", name=blank, ward="A")


@given(names, names)
def test_finder_r_001_report_matching_admission_merges(name, ward):
    organ = new_organ()
    pid = organ.call("admit_patient", name=name, ward=ward)["id"]
    assert organ.call("report_missing", name=name) == {"id": pid, "merged": True}
    assert len(organ.call("find_person", name=name)["people"]) == 1


@given(names, names)
def test_finder_r_001_report_without_match_is_new(a, b):
    organ = new_organ()
    pid = organ.call("admit_patient", name=a, ward="A")["id"]
    r = organ.call("report_missing", name=b)
    assert r["merged"] == (a.casefold() == b.casefold())
    assert (r["id"] == pid) == r["merged"]
'''

VACUOUS_TESTS = TESTS.split("@given(names, names)\ndef test_hospital_r_001")[0] + '''@given(names)
def test_hospital_r_001_runs(name):
    organ = new_organ()
    assert organ is not None
''' + "@given(names, names)\ndef test_finder_r_001" + TESTS.split("@given(names, names)\ndef test_finder_r_001", 1)[1]


def contract_missing_a_rule():
    c = copy.deepcopy(CONTRACT)
    c["tools"] = c["tools"][1:]
    c["tools"][0]["needs_confirmation"] = False
    return c


def raise_script():
    return ScriptedModel([
        tool_turn(("submit_contract", contract_missing_a_rule())),
        tool_turn(("submit_contract", CONTRACT)),
        tool_turn(("submit_tests", {"source": VACUOUS_TESTS})),
        tool_turn(("submit_tests", {"source": TESTS})),
        tool_turn(("submit_implementation", {"source": BUGGY_IMPL})),
        tool_turn(("submit_implementation", {"source": IMPL})),
    ])


def approved_run(root):
    r = root / "runs" / "20261121T000000Z"
    r.mkdir(parents=True)
    for organ, d in DOSSIERS.items():
        (r / organ).mkdir()
        _write_json(r / organ / "dossier.json", d)
    _write_json(r / "run.json", {"run_id": r.name, "field": "crisis-test",
                                 "organs": [{"id": o, "status": d["status"]} for o, d in DOSSIERS.items()]})
    (root / "security.md").write_text(BASELINE_MD, encoding="utf-8")
    run_judge(r, judge_script(), root / "security.md")
    assert answer_judge(r, {"action": "approve", "by": "Coordinator A"})["status"] == "approved"
    return r


@pytest.fixture(scope="module")
def raised(tmp_path_factory):
    root = tmp_path_factory.mktemp("raise")
    run = approved_run(root)
    model = raise_script()
    res = run_raise(run, model, mutant_limit=6, threshold=0.5)
    return run, model, res


@pytest.fixture
def run_copy(raised, tmp_path):
    dst = tmp_path / "run"
    shutil.copytree(raised[0], dst, ignore=shutil.ignore_patterns("live", "heartbeat"))
    return dst


# --- runtime ----------------------------------------------------------------------------------

def test_store_roundtrip_and_find():
    s = Store()
    a = s.put("Person", {"name": "Ana"})
    s.put("Person", {"name": "Bo", "id": "b"})
    assert s.get("Person", a)["name"] == "Ana" and s.get("Person", "missing") is None
    assert [p["id"] for p in s.find("Person", name="Bo")] == ["b"]
    assert s.delete("Person", "b") and not s.delete("Person", "b")
    with pytest.raises(TypeError):
        s.put("", {})


@pytest.mark.parametrize("src, needle", [
    ("import os", "import os is not allowed"),
    ("from subprocess import run", "from subprocess import is not allowed"),
    ("from . import x", "from None import is not allowed"),
    ("x = eval('1')", "eval is not allowed"),
    ("x = open('f')", "open is not allowed"),
    ("x = ().__class__", "dunder attribute __class__"),
    ("def f(store):\n    return store._db.execute(1)", "private attribute _db"),
    ("def f(:\n", "syntax error"),
    # ways around the attribute checks; each one reached the raw connection or module globals before
    ("def f(store):\n    return getattr(store, '_db')", "getattr is not allowed"),
    ("def f(store):\n    return '{0.__class__}'.format(store)", ".format is not allowed"),
    ("def f(store):\n    return str.format_map('{x.__class__}', {'x': store})", ".format_map is not allowed"),
    ("def f(store):\n    return __builtins__", "dunder name __builtins__"),
    ("import typing\ndef f(store):\n    return typing.get_type_hints(f)", ".get_type_hints is not allowed"),
    ("from typing import get_type_hints", "import of get_type_hints is not allowed"),
    ("from string import Formatter", "import of Formatter is not allowed"),
    ("from json import *", "import of * is not allowed"),
    ("def f(store):\n    return type(store).mro()", "type is not allowed"),
])
def test_code_problems(src, needle):
    assert any(needle in p for p in code_problems(src, ALLOWED_IMPORTS))


def test_code_problems_accept_clean_code():
    assert code_problems(IMPL, ALLOWED_IMPORTS) == []
    assert code_problems("def f(store, *, name):\n    return {'msg': f'hello {name}'}", ALLOWED_IMPORTS) == []


def test_signature_problems():
    c = {"tools": CONTRACT["tools"]}
    assert signature_problems(IMPL, c) == []
    bad = IMPL.replace("def find_person(store, *, name)", "def find_person(store, name)")
    assert any("keyword-only parameter name is missing" in p for p in signature_problems(bad, c))
    assert any("only positional parameter" in p for p in signature_problems(bad, c))
    gone = IMPL.replace("def find_person", "def find_people")
    assert "missing function find_person" in signature_problems(gone, c)


def test_organ_enforces_the_contract(tmp_path):
    (tmp_path / "impl.py").write_text(IMPL, encoding="utf-8")
    o = Organ({"tools": CONTRACT["tools"]}, load_impl(tmp_path / "impl.py"))
    with pytest.raises(Rejected, match="invalid arguments"):
        o.call("admit_patient", name="A")
    with pytest.raises(Rejected, match="invalid arguments"):
        o.call("admit_patient", name="A", ward="B", extra=1)
    with pytest.raises(Rejected, match="blank"):
        o.call("admit_patient", name="  ", ward="B")
    with pytest.raises(Rejected, match="unknown tool"):
        o.call("nope")
    (tmp_path / "bad.py").write_text(IMPL.replace('return {"id": store.put', 'return {"idx": store.put'), encoding="utf-8")
    o2 = Organ({"tools": CONTRACT["tools"]}, load_impl(tmp_path / "bad.py"))
    with pytest.raises(RuntimeError, match="broke its output schema"):
        o2.call("admit_patient", name="A", ward="B")


# --- Burn -------------------------------------------------------------------------------------

def test_rule_of_test_names():
    assert rule_of_test("test_finder_r_001_x") == "FINDER-R-001"
    assert rule_of_test("test_finder_r_001") == "FINDER-R-001"
    assert rule_of_test("test_something") is None


def test_test_problems():
    rules = ["FINDER-R-001", "HOSPITAL-R-001"]
    assert check_tests(TESTS, rules) == []
    assert "rule OTHER-R-001 has no test" in check_tests(TESTS, rules + ["OTHER-R-001"])
    assert any("is not a rule" in p for p in check_tests(TESTS, ["FINDER-R-001"]))
    no_given = TESTS.replace("@given(st.text(\" \", min_size=1, max_size=5))\n", "").replace(
        "@given(names, names)\ndef test_hospital", "def test_hospital")
    assert any("HOSPITAL-R-001 has no property-based test" in p for p in check_tests(no_given, rules))
    assert any("names must start" in p for p in check_tests(TESTS + "\n\ndef test_misc():\n    pass\n", rules))
    assert any("import os" in p for p in check_tests("import os\n" + TESTS, rules))
    assert any("use `from harness import" in p for p in check_tests("import harness\n" + TESTS, rules))
    assert any("not Organ" in p for p in check_tests("from harness import Organ\n" + TESTS, rules))


def test_mutants_spread_over_every_site():
    labels = [l for l, _ in mutants(IMPL, 50)]
    assert {"line 10: not removed", "line 17: Eq -> NotEq", "line 24: In -> NotIn"} <= set(labels)
    assert len(labels) > 10
    assert mutants(IMPL, 0) == [] and len(mutants(IMPL, 2)) == 2
    assert mutants("x = 'a'", 5) == []


def test_null_impl_has_every_tool():
    src = null_impl({"tools": CONTRACT["tools"]})
    assert all(f"def {t['name']}(store, **kwargs)" in src for t in CONTRACT["tools"])


# --- Raise ------------------------------------------------------------------------------------

def people_brief(run):
    plan = json.loads((run / "judge" / "plan.json").read_text(encoding="utf-8"))
    from kodoku.judge import load_run
    _, dossiers = load_run(run)
    return target_brief(plan, dossiers, "people", ["finder", "hospital"])


def test_target_brief_drops_lost_rules(raised):
    b = people_brief(raised[0])
    assert [r["id"] for r in b["rules"]] == ["FINDER-R-001", "HOSPITAL-R-001"]  # FINDER-R-002 was lost
    assert [g["baseline_rule"] for g in b["baseline_gaps"]] == ["BL-01", "BL-02"]
    assert [e["name"] for e in b["entities"]] == ["Person"]


@pytest.mark.parametrize("change, expected", [
    (lambda c: c["tools"].pop(0), "rule HOSPITAL-R-001 is not served by any tool"),
    (lambda c: c["tools"].append(copy.deepcopy(c["tools"][0])), "tool admit_patient is defined twice"),
    (lambda c: c["tools"][0].update(needs_confirmation=False), "so needs_confirmation must be true"),
    (lambda c: c["tools"][2].update(needs_confirmation=True), "a read-only tool does not need confirmation"),
    (lambda c: c["tools"][0]["rules"].append("FINDER-R-002"), "FINDER-R-002 is not a rule of target people"),
    (lambda c: c["tools"][0]["input_schema"].pop("additionalProperties"), "additionalProperties to false"),
    (lambda c: c["tools"][0]["input_schema"].update(type="array"), "input_schema must have type object"),
    (lambda c: c["tools"][0]["output_schema"].update(type=5), "output_schema is not a valid JSON Schema"),
    (lambda c: c["tools"][0]["input_schema"]["properties"].update({"class": NAME}), "'class' must be a lower-case identifier"),
    (lambda c: c["tools"][0]["input_schema"]["required"].append("age"), "required input 'age' is not a property"),
    (lambda c: c["tools"][0].update(name="store"), "the name is reserved"),
    (lambda c: c["tools"][0]["input_schema"]["properties"].update({"type": NAME}), "'type' would shadow a name"),
    (lambda c: c["baseline"].pop(), "baseline gap BL-02 must be answered exactly once"),
    (lambda c: c["baseline"].append({"baseline_rule": "BL-09", "how": "x"}), "BL-09 is not a baseline gap"),
])
def test_check_contract_catches(raised, change, expected):
    c = copy.deepcopy(CONTRACT)
    change(c)
    assert any(expected in e for e in check_contract(c, people_brief(raised[0]))), check_contract(c, people_brief(raised[0]))


def test_good_contract_passes(raised):
    assert check_contract(CONTRACT, people_brief(raised[0])) == []


def test_raise_end_to_end(raised):
    run, model, res = raised
    assert res == [{"target": "people", "passed": True, "reason": "", "mutation_score": 9 / 12}]  # three planted bugs in each of the four functions
    # real gaps in the scripted tests: nothing asserts case-insensitive merging or that names are trimmed
    assert json.loads((run / "raise" / "people" / "burn.json").read_text(encoding="utf-8"))["survivors"] == [
        "line 5: .casefold() removed", "line 12: .strip() removed", "line 19: .strip() removed"]
    msgs = [json.dumps(c["messages"][-1]["content"]) for c in model.calls]
    assert "rule HOSPITAL-R-001 is not served by any tool" in msgs[1]
    assert "every test of HOSPITAL-R-001 passes against an implementation that does nothing" in msgs[3]
    assert "test_finder_r_001_report_matching_admission_merges" in msgs[5]
    # the test writer never saw an implementation, the implementer never got a way to edit tests
    tests_call = model.calls[2]
    assert "def admit_patient" not in json.dumps(tests_call["messages"])
    # its only tools edit its own draft; none reaches the tests or the plan
    assert [t["name"] for t in model.calls[4]["tools"]] == ["put_section", "remove_sections", "view_source",
                                                            "dispute_test", "contract_problem", "submit_implementation"]
    d = run / "raise" / "people"
    lock = json.loads((d / "raised.json").read_text(encoding="utf-8"))
    assert lock["plan_sha256"] and lock["mcp_protocol"] and not (d / "failure.txt").exists()
    assert json.loads((d / "burn.json").read_text(encoding="utf-8"))["passed"] is True


def test_a_disputed_test_goes_back_to_its_writer_once(tmp_path):
    run = approved_run(tmp_path)
    disputed = "test_finder_r_001_report_matching_admission_merges"
    other = "test_finder_r_001_report_without_match_is_new"  # the implementation that never merges fails it too
    why = "FINDER-R-001 says a report that matches an admission is merged; this test asks for more than that"
    model = ScriptedModel([
        tool_turn(("submit_contract", CONTRACT)),
        tool_turn(("submit_tests", {"source": TESTS})),
        tool_turn(("dispute_test", {"test": "test_nothing_like_this", "rule": "FINDER-R-001", "why": why}),
                  ("dispute_test", {"test": disputed, "rule": "NOT-A-RULE", "why": why}),
                  ("dispute_test", {"test": disputed, "rule": "FINDER-R-001", "why": why}),
                  ("submit_implementation", {"source": BUGGY_IMPL})),  # refused: the other failing test is not disputed
        tool_turn(("dispute_test", {"test": other, "rule": "FINDER-R-001", "why": why}),
                  ("submit_implementation", {"source": BUGGY_IMPL})),
        tool_turn(("submit_tests", {"source": TESTS})),  # the writer reads the rule and keeps its test
        tool_turn(("submit_implementation", {"source": IMPL})),
    ])
    res = run_raise(run, model, mutant_limit=6, threshold=0.5)
    assert res[0]["passed"] is True, res
    results = [json.dumps(m["content"]) for c in model.calls for m in c["messages"] if m["role"] == "user"]
    assert any("there is no test named 'test_nothing_like_this'" in r for r in results)
    assert any("'NOT-A-RULE' is not a rule of this organ" in r for r in results)
    assert any(f"failing: {other}" in r for r in results)
    # the test writer got the dispute, from someone who never wrote the tests
    back = json.dumps(model.calls[4]["messages"])
    assert model.calls[4]["system"].startswith("You write the spec tests")
    assert "contradict their rules" in back and disputed in back and other in back and "def admit_patient" not in back
    # one round only: the second implementer cannot dispute again
    assert "dispute_test" not in [t["name"] for t in model.calls[5]["tools"]]
    log = json.loads((run / "raise" / "people" / "log.json").read_text(encoding="utf-8"))
    assert [x["step"] for x in log] == ["contract", "tests", "implement", "tests", "implement", "burn"]
    assert log[2]["disputed"] == [{"test": n, "rule": "FINDER-R-001", "why": why} for n in sorted([disputed, other])]
    assert log[3]["answering"] == log[2]["disputed"]


def test_raise_refuses_unapproved_or_unknown(tmp_path, raised):
    with pytest.raises(RaiseError, match="run the Judge first"):
        run_raise(tmp_path, ScriptedModel([]))
    with pytest.raises(RaiseError, match="not targets of the plan"):
        run_raise(raised[0], ScriptedModel([]), only=["nobody"])


def test_raise_never_overwrites_without_restart(run_copy):
    with pytest.raises(RaiseError, match="already raised"):
        run_raise(run_copy, ScriptedModel([]))
    assert (run_copy / "raise" / "people" / "raised.json").exists()


def test_raise_refuses_tampered_plan(run_copy):
    p = run_copy / "judge" / "plan.json"
    plan = json.loads(p.read_text(encoding="utf-8"))
    plan["organs"][2]["reason"] = "edited later"
    p.write_text(json.dumps(plan), encoding="utf-8")
    with pytest.raises(RaiseError, match="changed after it was approved"):
        run_raise(run_copy, ScriptedModel([]))


def test_failed_agent_leaves_no_lock(run_copy):
    res = run_raise(run_copy, ScriptedModel([tool_turn(("submit_contract", contract_missing_a_rule()))]),
                    mutant_limit=2, restart=True)
    assert res[0]["passed"] is False and "contract writer" in res[0]["reason"]
    assert not (run_copy / "raise" / "people" / "raised.json").exists()
    assert (run_copy / "raise" / "people" / "failure.txt").exists()


def test_low_mutation_score_gets_one_strengthening_round(run_copy, monkeypatch):
    shutil.rmtree(run_copy / "raise")
    reports = iter([
        {"passed": False, "tests_pass": True, "failing_tests": [], "failure_detail": "", "vacuous_rules": [],
         "mutation_score": 0.2, "mutants_total": 5, "survivors": ["line 9: Eq -> NotEq"], "threshold": 0.5},
        {"passed": True, "tests_pass": True, "failing_tests": [], "failure_detail": "", "vacuous_rules": [],
         "mutation_score": 0.8, "mutants_total": 5, "survivors": ["x"], "threshold": 0.5},
    ])

    class Rep:
        def __init__(self, d):
            self.d = d
            self.passed = d["passed"]
            self.mutation_score = d["mutation_score"]

        def as_dict(self):
            return self.d

    monkeypatch.setattr(raising, "burn", lambda *a, **k: Rep(next(reports)))
    model = ScriptedModel([
        tool_turn(("submit_contract", CONTRACT)),
        tool_turn(("submit_tests", {"source": TESTS})),
        tool_turn(("submit_implementation", {"source": IMPL})),
        tool_turn(("submit_tests", {"source": TESTS})),   # strengthened (same tests still pass: no new impl needed)
    ])
    res = run_raise(run_copy, model)
    assert res[0]["passed"] and res[0]["mutation_score"] == 0.8
    assert "line 9: Eq -> NotEq" in json.dumps(model.calls[3]["messages"])
    assert len(model.calls) == 4


# --- Fuse -------------------------------------------------------------------------------------

def call(server, name, args, accept=None):
    import mcp_types as t
    from mcp import Client

    async def cb(ctx, params):
        return t.ElicitResult(action="accept", content={"ok": True}) if accept else t.ElicitResult(action="decline")

    async def go():
        kw = {} if accept is None else {"elicitation_callback": cb}
        async with Client(server, **kw) as c:
            return await c.call_tool(name, args)
    return anyio.run(go)


def flatten(exc):
    if isinstance(exc, BaseExceptionGroup):
        return [m for sub in exc.exceptions for m in flatten(sub)]
    return [str(exc)]


def test_gateway_finds_describes_and_confirms(run_copy):
    gw = open_app(run_copy)
    assert sorted(gw.organs) == ["people"] and gw.refused == {}
    s = serve_gateway(gw)
    found = call(s, "find_tools", {"query": "admit a patient to a ward"}).structured_content["tools"]
    assert found[0]["name"] == "people__admit_patient" and found[0]["needs_confirmation"]
    d = call(s, "describe_tool", {"name": "people__admit_patient"}).structured_content
    assert d["rules"] == ["HOSPITAL-R-001"] and d["input_schema"]["required"] == ["name", "ward"]

    r = call(s, "call_tool", {"name": "people__admit_patient", "arguments": {"name": "Ana", "ward": "B2"}}, accept=False)
    assert r.is_error and "nothing was changed" in r.content[0].text
    assert gw.store.all("Person") == []
    with pytest.raises(BaseException) as e:  # a client that cannot ask is refused: fail closed
        call(s, "call_tool", {"name": "people__admit_patient", "arguments": {"name": "Ana", "ward": "B2"}})
    assert "Elicitation not supported" in " ".join(flatten(e.value))
    assert gw.store.all("Person") == []
    r = call(s, "call_tool", {"name": "people__admit_patient", "arguments": {"name": "Ana", "ward": "B2"}}, accept=True)
    assert not r.is_error and r.structured_content["id"]
    r = call(s, "call_tool", {"name": "people__find_person", "arguments": {"name": "ana"}})
    assert r.structured_content["people"][0]["ward"] == "B2"

    for name, args, needle in [
        ("call_tool", {"name": "people__nope", "arguments": {}}, "no tool"),
        ("call_tool", {"name": "nobody__find_person", "arguments": {}}, "no tool"),
        ("call_tool", {"name": "people__find_person", "arguments": {"name": ""}}, "invalid arguments"),
        ("call_tool", {"name": "people__find_person"}, "invalid arguments"),
        ("hack", {}, "unknown tool"),
    ]:
        r = call(s, name, args)
        assert r.is_error and needle in r.content[0].text, (name, args)
    lines = [json.loads(l) for l in (run_copy / "live" / "audit.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [l["outcome"] for l in lines] == ["declined", "ok", "ok", "refused"]
    assert all("Ana" not in json.dumps(l) for l in lines)  # argument values are never logged


def test_gateway_refuses_changed_code(run_copy):
    impl = run_copy / "raise" / "people" / "impl.py"
    impl.write_text(impl.read_text(encoding="utf-8") + "\n# edited after Burn\n", encoding="utf-8")
    gw = open_app(run_copy)
    assert gw.organs == {} and "impl changed after it passed Burn" in gw.refused["people"]
    (run_copy / "raise" / "people" / "raised.json").unlink()
    assert "did not pass Burn" in open_app(run_copy).refused["people"]
    with pytest.raises(FileNotFoundError):
        Gateway(run_copy / "nothing", Store())


# --- Live -------------------------------------------------------------------------------------

def test_live_answers_through_the_gateway_and_cannot_cite_unread_tools(run_copy):
    gw = open_app(run_copy)
    asked = []
    model = ScriptedModel([
        tool_turn(("find_tools", {"query": "admit patient"})),
        tool_turn(("call_tool", {"name": "people__admit_patient", "arguments": {"name": "Ana", "ward": "B2"}})),
        tool_turn(("call_tool", {"name": "people__find_person", "arguments": {"name": "Ana"}})),
        tool_turn(("submit_answer", {"answer": "Ana is in ward B2.", "used_tools": ["people__report_missing"]})),
        tool_turn(("submit_answer", {"answer": "Ana is in ward B2.", "used_tools": ["people__find_person"]})),
    ])
    res = ask(gw, model, "Admit Ana to B2, then tell me where she is.", lambda m: asked.append(m) or True)
    assert res.outcome == "answered" and res.answer == "Ana is in ward B2."
    assert len(asked) == 1 and "people__admit_patient" in asked[0]
    assert "'people__report_missing' was not called successfully" in json.dumps(model.calls[4]["messages"][-1])


def test_live_declined_change_changes_nothing(run_copy):
    gw = open_app(run_copy)
    model = ScriptedModel([
        tool_turn(("call_tool", {"name": "people__admit_patient", "arguments": {"name": "Bo", "ward": "C"}})),
        tool_turn(("submit_answer", {"answer": "The coordinator declined; nothing changed.", "used_tools": []})),
    ])
    res = ask(gw, model, "Admit Bo to C.", lambda m: False)
    assert res.outcome == "answered" and gw.store.all("Person") == []
    assert "not confirmed" in json.dumps(model.calls[1]["messages"][-1])


# --- Heartbeat --------------------------------------------------------------------------------

def test_heartbeat_alive_then_sick(run_copy):
    rep = beat(run_copy, scanner=None)
    assert rep["targets"] == [{"target": "people", "ok": True, "problems": []}]
    assert rep["environment"]["outcome"] == "not-run" and rep["ok"] is False  # no scanner is not a pass
    assert len(list((run_copy / "heartbeat").glob("*.json"))) == 1

    lock = run_copy / "raise" / "people" / "raised.json"
    data = json.loads(lock.read_text(encoding="utf-8"))
    data["mcp_protocol"] = "2024-11-05"
    lock.write_text(json.dumps(data), encoding="utf-8")
    assert "raised under MCP 2024-11-05" in beat(run_copy, None)["targets"][0]["problems"][0]

    t = run_copy / "raise" / "people" / "test_organ.py"
    t.write_text(t.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    assert "tests changed after it passed Burn" in beat(run_copy, None)["targets"][0]["problems"][0]



def test_heartbeat_calls_a_part_sick_when_the_approved_plan_was_changed(run_copy):
    # the gateway refuses every part raised for another plan; Heartbeat once still called them alive
    plan = run_copy / "judge" / "plan.json"
    assert plan.is_file()
    data = json.loads(plan.read_text(encoding="utf-8"))
    data["organs"][0]["reason"] += " (changed after approval)"
    plan.write_text(json.dumps(data), encoding="utf-8")
    assert open_app(run_copy).organs == {}
    t = beat(run_copy, None, scan=False)["targets"][0]
    assert t["ok"] is False and "another plan than the one a person approved" in t["problems"][0]

def test_heartbeat_ci_pins_every_action(tmp_path):
    wf, ren = write_ci(tmp_path, "app/run")
    doc = yaml.safe_load(wf.read_text(encoding="utf-8"))
    uses = [s["uses"] for s in doc["jobs"]["beat"]["steps"] if "uses" in s] + [doc["jobs"]["osv"]["uses"]]
    assert len(uses) == 3 and all(re.search(r"@[0-9a-f]{40}$", u) for u in uses)
    assert doc["permissions"] == {"contents": "read"}
    assert all(re.fullmatch(r"[0-9a-f]{40}", sha) for sha, _ in PINS.values())
    assert "helpers:pinGitHubActionDigests" in json.loads(ren.read_text(encoding="utf-8"))["extends"]


# --- command line -----------------------------------------------------------------------------

def test_gateway_over_real_stdio(run_copy):
    import sys
    from mcp import Client, StdioServerParameters

    params = StdioServerParameters(command=sys.executable, args=["-m", "kodoku.cli", "gateway", str(run_copy)])

    async def go():
        async with Client(params) as c:
            names = [t.name for t in (await c.list_tools()).tools]
            status = await c.call_tool("app_status", {})
            return names, status
    names, status = anyio.run(go)
    assert names == ["find_tools", "describe_tool", "call_tool", "app_status", "list_links", "pass_link"]
    assert status.structured_content == {"served": ["people"], "refused": {}, "audit": "ok",
                                         "links": [], "links_refused": {}}


def test_cli_new_commands(run_copy, tmp_path, capsys):
    from kodoku.cli import main
    empty = tmp_path / "empty"
    empty.mkdir()
    assert main(["raise", str(empty)]) == 2
    assert "run the Judge first" in capsys.readouterr().err
    assert main(["gateway", str(empty)]) == 2
    assert main(["ask", str(empty), "who is missing?"]) == 2
    assert main(["heartbeat", str(empty), "--no-scan"]) == 2
    assert main(["heartbeat", str(run_copy), "--osv-scanner", str(tmp_path / "missing.exe")]) == 2
    capsys.readouterr()
    assert main(["heartbeat", str(run_copy), "--no-scan", "--write-ci", str(tmp_path / "repo")]) == 0
    out = capsys.readouterr().out
    assert "people" in out and "alive" in out and "heartbeat.yml" in out


def test_cli_ask_with_nothing_served(run_copy, capsys):
    from kodoku.cli import main
    (run_copy / "raise" / "people" / "raised.json").unlink()
    assert main(["ask", str(run_copy), "who is missing?"]) == 2
    assert "nothing to ask" in capsys.readouterr().err


def test_runs_folder_resolves_to_newest_raised_run(run_copy, tmp_path):
    from kodoku.cli import _resolve_run
    root = run_copy.parent
    (root / "20990101T000000Z").mkdir()  # newer, but has no run.json: ignored
    assert _resolve_run(str(root)) == run_copy
    assert _resolve_run(str(run_copy)) == run_copy
    assert _resolve_run(str(tmp_path / "nope")) == tmp_path / "nope"


def test_the_implementer_builds_in_sections_and_fixes_only_the_failing_one(tmp_path):
    from kodoku.srcdraft import split_module
    good, bad = dict(split_module(IMPL)), dict(split_module(BUGGY_IMPL))
    (broken,) = [n for n in good if good[n] != bad[n]]
    run = approved_run(tmp_path)
    model = ScriptedModel([
        tool_turn(("submit_contract", CONTRACT)),
        tool_turn(("submit_tests", {"source": TESTS})),
        tool_turn(*[("put_section", {"name": n, "code": c}) for n, c in bad.items()]),
        tool_turn(("submit_implementation", {})),
        tool_turn(("put_section", {"name": broken, "code": good[broken]})),  # only the wrong part again
        tool_turn(("submit_implementation", {})),
    ])
    res = run_raise(run, model, mutant_limit=6, threshold=0.5)
    assert res[0]["passed"] is True
    said = json.dumps(model.calls[4]["messages"][-1]["content"])
    assert "test_finder_r_001_report_matching_admission_merges" in said  # the failing test was reported
    impl = (run / "raise" / "people" / "impl.py").read_text(encoding="utf-8")
    assert good[broken] in impl and impl.count("def ") == IMPL.count("def ")
    assert "Build the module in the draft with put_section" in model.calls[2]["system"]


def test_an_empty_draft_is_refused_not_run(tmp_path):
    run = approved_run(tmp_path)
    model = ScriptedModel([tool_turn(("submit_contract", CONTRACT)), tool_turn(("submit_tests", {})),
                           tool_turn(("submit_tests", {"source": TESTS}))] + [tool_turn(("submit_implementation", {}))] * 3)
    run_raise(run, model, mutant_limit=6, threshold=0.5)
    assert "the draft is empty" in json.dumps(model.calls[2]["messages"][-1]["content"])


def test_the_contract_is_built_a_few_items_at_a_time():
    from kodoku.agent import ToolFailure
    from kodoku.raising import contract_tools
    draft = {"tools": [], "baseline": [], "links": []}
    t = {x.name: x for x in contract_tools(draft)}
    first, rest = CONTRACT["tools"][:1], CONTRACT["tools"][1:]
    t["put_tools"].handler({"items": first})
    t["put_tools"].handler({"items": rest})
    changed = dict(first[0], description="changed")
    assert t["put_tools"].handler({"items": [changed]}) == f"tools: {len(CONTRACT['tools'])} items"  # replaced, not added
    assert draft["tools"][0]["description"] == "changed"
    assert first[0]["name"] in t["view_contract"].handler({})
    assert t["view_contract"].handler({"part": "tools"}).startswith(f"items 0 to {len(CONTRACT['tools']) - 1} of ")
    t["remove_contract_items"].handler({"part": "tools", "keys": [first[0]["name"]]})
    assert [x["name"] for x in draft["tools"]] == [x["name"] for x in rest]
    for j in range(3):  # 30 more tools still fit
        t["put_tools"].handler({"items": [dict(first[0], name=f"tool_{j}_{i}") for i in range(10)]})
    kept = len(draft["tools"])
    with pytest.raises(ToolFailure, match="at most 40"):  # 10 more would pass the contract's limit
        t["put_tools"].handler({"items": [dict(first[0], name=f"more_{i}") for i in range(10)]})
    assert len(draft["tools"]) == kept  # nothing from the refused call was kept


def test_a_rerun_keeps_what_passed_and_continues_what_failed(run_copy):
    people = run_copy / "raise" / "people"
    good = (people / "raised.json").read_text("utf-8")
    (people / "raised.json").unlink()                       # as after a failed implementer
    (people / "impl.py").write_text(BUGGY_IMPL, encoding="utf-8")
    model = ScriptedModel([tool_turn(("submit_implementation", {"source": IMPL}))])
    res = run_raise(run_copy, model, mutant_limit=6, threshold=0.5)
    assert len(model.calls) == 1 and res[0]["passed"], res  # no contract or test agent was paid for again
    assert json.loads((people / "raised.json").read_text("utf-8"))["contract_sha256"] == json.loads(good)["contract_sha256"]


def test_a_rerun_never_trusts_changed_leftovers(run_copy):
    from kodoku.judge import load_run, require_approved, targets_of
    from kodoku.raising import kept_work, target_brief
    plan = require_approved(run_copy / "judge" / "plan.json")
    _, dossiers = load_run(run_copy)
    organs = targets_of(plan["organs"])["people"]
    brief, people = target_brief(plan, dossiers, "people", organs), run_copy / "raise" / "people"
    assert set(kept_work(people, brief)) == {"contract", "tests", "impl"}
    assert kept_work(people, {**brief, "organs": ["other"]}) == {}                # another brief
    rep = json.loads((people / "burn.json").read_text("utf-8"))
    (people / "burn.json").write_text(json.dumps({**rep, "contract_problems": ["fails on unseen inputs"]}), encoding="utf-8")
    assert kept_work(people, brief)["redo"] == "fails on unseen inputs"           # not simply run again
    (people / "test_organ.py").write_text(VACUOUS_TESTS, encoding="utf-8")
    assert set(kept_work(people, brief)) == {"contract", "impl"}  # tests that prove nothing; the code stays a draft
    (people / "contract.json").write_text("{}", encoding="utf-8")
    assert kept_work(people, brief) == {}


def test_an_implementation_left_by_a_failed_raise_is_checked_before_it_is_used(run_copy):
    people = run_copy / "raise" / "people"
    (people / "raised.json").unlink()
    (people / "impl.py").write_text("import os\n" + IMPL, encoding="utf-8")  # would pass the tests
    model = ScriptedModel([tool_turn(("submit_implementation", {"source": IMPL}))])
    assert run_raise(run_copy, model, mutant_limit=2, threshold=0.0)[0]["passed"] and len(model.calls) == 1


def test_ci_is_not_written_for_a_run_git_ignores(tmp_path):
    import subprocess
    from kodoku.heartbeat import write_ci
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / ".gitignore").write_text("runs/\n", encoding="utf-8")
    with pytest.raises(ValueError, match="ignored by git"):
        write_ci(tmp_path, "runs/x")
    assert not (tmp_path / ".github").exists()
    assert write_ci(tmp_path, "app/x")


def test_live_reads_a_long_result_to_its_end(run_copy):
    from kodoku.live import ask
    gw = open_app(run_copy)
    try:
        gw.find = lambda q: [{"name": f"tool{i}", "description": "d" * 200} for i in range(300)] + [{"name": "THE-LAST"}]

        def last(system, messages, tools):
            text = str(messages[-1]["content"])
            assert "[cut:" not in text
            import re
            m = re.search(r"call more with result (\d+) and part (\d+)", text)
            if m:
                model._script.insert(0, last)
                return tool_turn(("more", {"result": int(m[1]), "part": int(m[2])}))
            assert "THE-LAST" in text
            return tool_turn(("submit_answer", {"answer": "ok", "used_tools": ["find_tools"]}))
        model = ScriptedModel([tool_turn(("find_tools", {"query": "all"})), last])
        assert ask(gw, model, "q", lambda m: False).answer == "ok" and len(model.calls) > 4
    finally:
        gw.close()


def test_field_types_in_the_words_of_old_code_get_the_shape_of_their_family():
    from kodoku.raising import DATE, DATETIME, field_shape
    assert field_shape("bigint") == field_shape("INT64") == field_shape(" Integer ") == {"type": "integer"}
    assert field_shape("double") == field_shape("decimal(10, 2)") == field_shape("Double Precision") == {"type": "number"}
    assert field_shape("tinyint(1)") == field_shape("bool") == {"type": "boolean"}
    assert field_shape("tinyint(4)") == {"type": "integer"}
    assert field_shape("string(100)") == field_shape("VARCHAR(100)") == {"type": "string", "maxLength": 100}
    assert field_shape("character varying (20)") == {"type": "string", "maxLength": 20}
    assert field_shape("timestamp with time zone") == field_shape("DATETIME") == DATETIME
    assert field_shape("date") == DATE
    # unknown or odd: text, never refused
    assert field_shape("geometry(Point,4326)") == field_shape("") == field_shape("List<String>") == \
        {"type": "string", "maxLength": 8000}
    assert field_shape("varchar(0)") == {"type": "string", "maxLength": 8000}


def test_a_contract_whose_stored_records_no_tool_shows_is_refused():
    from kodoku.conformance import unseen_creates
    typed = json.loads(json.dumps(CONTRACT))
    typed["tools"][2]["output_schema"]["properties"]["people"] = {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "properties": {"id": {"type": "string"}, "name": NAME}}}
    # find_person shows a name: report_missing (name) is seen, admit_patient (name, ward) is seen by half
    assert unseen_creates(typed) == []
    typed["tools"][0]["input_schema"]["properties"].update(bed={"type": "integer"}, doctor={"type": "string"})
    assert unseen_creates(typed) == ["admit_patient"]  # only 1 of its 4 fields ever comes back
    # a read tool of undeclared shape may show anything: nothing is refused on a guess
    assert unseen_creates(CONTRACT) == []


def test_a_test_that_breaks_before_it_checks_anything_is_sent_back():
    from kodoku.raising import _null_check
    broken = '''from hypothesis import given, strategies as st
from harness import new_organ


@given()
def test_hospital_r_001_admits():
    assert new_organ().call("admit_patient", name="A", ward="B")["id"]
'''
    errs = _null_check(dict(CONTRACT, rules=["HOSPITAL-R-001", "FINDER-R-001"]), broken)
    assert any(e.startswith("test_hospital_r_001_admits is broken, not failing: hypothesis.errors.InvalidArgument")
               for e in errs), errs


def test_a_write_tool_of_many_values_that_nothing_shows_is_refused_whatever_its_verb():
    from kodoku.conformance import creates, unseen_creates
    S = {"type": "string"}
    configure = {"name": "configure_layer", "read_only": False, "needs_confirmation": False, "rules": [],
                 "input_schema": {"type": "object", "properties": {"layer_id": S, "url": S, "opacity": S, "title": S}},
                 "output_schema": {"type": "object", "properties": {"layer_id": S}}}
    toggle = dict(configure, name="set_layer_on", input_schema={"type": "object", "properties": {"layer_id": S, "on": S}})
    status = {"name": "app_status", "read_only": True, "needs_confirmation": False, "rules": [],
              "input_schema": {"type": "object", "properties": {}},
              "output_schema": {"type": "object", "properties": {"ok": S}}}
    assert not creates(configure)  # it takes its id: an upsert, not a create
    assert unseen_creates({"tools": [configure, toggle, status]}) == ["configure_layer"]  # a toggle is left alone
    echo = dict(configure, output_schema={"type": "object", "properties": {"layer_id": S, "url": S, "title": S}})
    assert unseen_creates({"tools": [echo, status]}) == []  # its own reply shows what it stored
    made = dict(configure, name="new_layer", input_schema={"type": "object", "properties": {"url": S}})
    assert creates(made)  # hands back an id it did not take: it makes something


def test_lifecycle_takes_whole_number_ids():
    from kodoku.conformance import _holds, _is_id
    assert _is_id(7) and _is_id("a") and not _is_id(True) and not _is_id(None) and not _is_id(1.5)
    assert _holds({"records": [{"incident_id": 7}]}, 7)


def test_a_contract_the_implementer_cannot_meet_goes_back_to_its_writer_once(tmp_path, monkeypatch):
    from kodoku import raising
    run = approved_run(tmp_path)
    fixed = json.loads(json.dumps(CONTRACT))
    fixed["tools"][2]["description"] = "Find people whose name contains the text; each with id, name and ward."
    real = raising.contract_check
    monkeypatch.setattr(raising, "contract_check", lambda c, src, *a: (
        ["failing: test_contract_lifecycle_0", "find_person broke its output schema"]
        if c["tools"][2]["description"] == CONTRACT["tools"][2]["description"] else real(c, src, *a)))
    why = "find_person's output schema forbids the id the lifecycle check reads back; the schema must allow it"
    model = ScriptedModel([
        tool_turn(("submit_contract", CONTRACT)),
        tool_turn(("submit_tests", {"source": TESTS})),
        tool_turn(("contract_problem", {"why": why}), ("submit_implementation", {"source": IMPL})),
        tool_turn(("submit_contract", fixed)),
        tool_turn(("submit_tests", {"source": TESTS})),
    ])
    res = run_raise(run, model, mutant_limit=6, threshold=0.5)
    assert res[0]["passed"] is True, res
    assert model.calls[3]["system"].startswith("You write the contract")
    back = json.dumps(model.calls[3]["messages"])
    assert "cannot be met" in back and "find_person broke its output schema" in back
    told = json.dumps(model.calls[4]["messages"])
    assert "changed after your tests were written" in told and "changed tools: find_person" in told
    assert len(model.calls) == 5  # the kept implementation already meets the new contract: no new implementer
    log = json.loads((run / "raise" / "people" / "log.json").read_text(encoding="utf-8"))
    assert [x["step"] for x in log][:5] == ["contract", "tests", "implement", "contract", "tests"]
    assert log[3]["answering"].startswith(why)
    c = json.loads((run / "raise" / "people" / "contract.json").read_text(encoding="utf-8"))
    assert c["tools"][2]["description"] == fixed["tools"][2]["description"]


def test_a_contract_problem_is_not_an_excuse_for_a_check_the_code_can_meet(tmp_path):
    run = approved_run(tmp_path)
    model = ScriptedModel([
        tool_turn(("submit_contract", CONTRACT)),
        tool_turn(("submit_tests", {"source": TESTS})),
        tool_turn(("contract_problem", {"why": "I think the contract is wrong somewhere but cannot say where it is"}),
                  ("submit_implementation", {"source": IMPL})),
    ])
    res = run_raise(run, model, mutant_limit=6, threshold=0.5)
    assert res[0]["passed"] is True, res  # its code met every check, so nothing was reopened
    assert not any(c["system"].startswith("You write the contract") for c in model.calls[1:])


def test_a_promise_burn_finds_broken_goes_back_to_the_implementer_once(tmp_path, monkeypatch):
    from kodoku import raising
    from kodoku.burn import BurnReport
    run = approved_run(tmp_path)
    real, calls = raising.burn, []
    seen = "fails on inputs the implementer had not seen: test_finder_r_001_x; AssertionError: 'O' matched"

    def burn_once_broken(c, impl, tests, rules, **kw):
        calls.append(impl)
        if len(calls) == 1:
            return BurnReport(False, True, [], "", [], 0.9, 10, [], 0.5, [seen], [], [], 7)
        return real(c, impl, tests, rules, **kw)

    monkeypatch.setattr(raising, "burn", burn_once_broken)
    seeds = []
    real_run = raising.run_tests
    monkeypatch.setattr(raising, "run_tests", lambda c, i, t, timeout=180, seed=None: (
        seeds.append(seed), real_run(c, i, t, timeout, seed))[1])
    model = ScriptedModel([
        tool_turn(("submit_contract", CONTRACT)),
        tool_turn(("submit_tests", {"source": TESTS})),
        tool_turn(("submit_implementation", {"source": IMPL})),
        tool_turn(("submit_implementation", {"source": IMPL})),
    ])
    res = run_raise(run, model, mutant_limit=6, threshold=0.5)
    assert res[0]["passed"] is True, res
    told = json.dumps(model.calls[3]["messages"])
    assert model.calls[3]["system"] == raising.IMPL_SYSTEM and "'O' matched" in told and "dispute it" in told
    assert 7 in seeds  # the repair was checked on the same unseen inputs
    log = json.loads((run / "raise" / "people" / "log.json").read_text(encoding="utf-8"))
    assert [x["step"] for x in log] == ["contract", "tests", "implement", "burn", "implement", "burn"]


def test_raise_only_given_twice_keeps_both(monkeypatch):
    import argparse
    from kodoku import cli
    seen = {}
    real = argparse.ArgumentParser.parse_args

    def grab(self, *a, **k):
        seen["ns"] = real(self, *a, **k)
        raise SystemExit(0)

    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", grab)
    with pytest.raises(SystemExit):
        cli.main(["raise", "runs/x", "--only", "a", "--only", "b", "c"])
    assert seen["ns"].only == ["a", "b", "c"]  # repeating --only once kept only the last


def test_a_bulk_create_is_found_by_the_records_it_returns_not_by_a_batch_id():
    from kodoku.conformance import id_places, lifecycle_problems, made_id
    S = {"type": "string"}
    rec = {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                      "properties": {"category_id": S, "title": S}}}
    imp = {"name": "import_categories", "read_only": False, "needs_confirmation": False, "rules": [],
           "input_schema": {"type": "object", "properties": {"names": {"type": "array", "items": S}}},
           "output_schema": {"type": "object", "properties": {"id": S, "categories": rec}}}
    lst = {"name": "list_categories", "read_only": True, "needs_confirmation": False, "rules": [],
           "input_schema": {"type": "object", "properties": {}, "required": []},
           "output_schema": {"type": "object", "properties": {"categories": rec}}}
    assert [p[:2] for p in id_places(imp)] == [("categories", "category_id"), (None, "id")]
    assert made_id({"id": "batch", "categories": [{"category_id": "c1", "title": "x"}]}, id_places(imp)) == "c1"
    assert made_id({"id": "batch", "categories": []}, id_places(imp)) == "batch"
    assert lifecycle_problems({"tools": [imp, lst]}) == []
    bare = dict(imp, output_schema={"type": "object", "properties": {"count": {"type": "integer"}}})
    assert "returns no id" in lifecycle_problems({"tools": [bare, lst]})[0]


def test_a_test_whose_call_the_contract_refuses_is_broken_even_among_many_failures():
    from kodoku.raising import _null_check
    filler = "".join(f'''

def test_hospital_r_001_filler_{i}():
    assert new_organ().call("admit_patient", name="A", ward="B")["id"] == "never-{'x' * 300}"
''' for i in range(40))
    src = f'''from harness import new_organ


def test_hospital_r_001_empty_ward():
    new_organ().call("admit_patient", name="A", ward="")
{filler}'''
    errs = _null_check(dict(CONTRACT, rules=["HOSPITAL-R-001", "FINDER-R-001"]), src)
    assert any(e.startswith("test_hospital_r_001_empty_ward is broken, not failing: kodoku.organ_runtime.Rejected: "
                            "invalid arguments") for e in errs), errs


def test_failed_kept_tests_become_the_writers_draft(tmp_path):
    from kodoku.raising import _load_part, kept_work, brief_sha, make_contract
    run = approved_run(tmp_path)
    plan = json.loads((run / "judge" / "plan.json").read_text(encoding="utf-8"))
    from kodoku.judge import load_run, targets_of
    _, dossiers = load_run(run)
    [(t, organs)] = targets_of(plan["organs"]).items()
    brief = target_brief(plan, dossiers, t, organs)
    d = run / "raise" / t
    d.mkdir(parents=True)
    (d / "brief.sha256").write_text(brief_sha(brief), encoding="utf-8")
    (d / "contract.json").write_text(json.dumps(make_contract(brief, CONTRACT)), encoding="utf-8")
    bad = "def test_nope():\n    pass\n"
    (d / "test_organ.py").write_text(bad, encoding="utf-8")
    kept = kept_work(d, brief)
    assert "tests" not in kept and "contract" in kept and "impl" not in kept  # no impl.py was left
    assert _load_part(d, "tests", brief) == bad


def test_a_test_module_that_does_not_load_is_refused_with_its_error():
    from kodoku.burn import null_impl, run_tests
    from kodoku.raising import _null_check
    src = '''from hypothesis import given, strategies as st
from harness import new_organ


@given(st.just(".")[:3])
def test_hospital_r_001_x(v):
    assert new_organ().call("admit_patient", name=v, ward="A")["id"]
'''
    c = dict(CONTRACT, rules=["HOSPITAL-R-001", "FINDER-R-001"])
    r = run_tests(c, null_impl(c), src)
    assert not r.ok and "could not be loaded" in r.detail and "not subscriptable" in r.detail
    errs = _null_check(c, src)
    assert errs and "not subscriptable" in errs[0]


def test_a_strengthen_round_that_catches_no_more_is_sent_back(run_copy, monkeypatch):
    shutil.rmtree(run_copy / "raise")
    reports = iter([
        {"passed": False, "tests_pass": True, "failing_tests": [], "failure_detail": "", "vacuous_rules": [],
         "mutation_score": 0.4, "mutants_total": 5, "survivors": ["line 9: Eq -> NotEq"], "threshold": 0.5},
        {"passed": True, "tests_pass": True, "failing_tests": [], "failure_detail": "", "vacuous_rules": [],
         "mutation_score": 0.8, "mutants_total": 5, "survivors": [], "threshold": 0.5},
    ])

    class Rep:
        def __init__(self, d):
            self.d, self.passed, self.mutation_score = d, d["passed"], d["mutation_score"]

        def as_dict(self):
            return self.d

    monkeypatch.setattr(raising, "burn", lambda *a, **k: Rep(next(reports)))
    scores = iter([(0.2, ["line 9: Eq -> NotEq"], 5), (0.4, ["line 9: Eq -> NotEq"], 5), (0.4, [], 5), (0.6, [], 5)])
    monkeypatch.setattr(raising, "mutation_run", lambda *a, **k: next(scores))
    model = ScriptedModel([
        tool_turn(("submit_contract", CONTRACT)),
        tool_turn(("submit_tests", {"source": TESTS})),
        tool_turn(("submit_implementation", {"source": IMPL})),
        tool_turn(("submit_tests", {"source": TESTS})),
        tool_turn(("submit_tests", {"source": TESTS})),
        tool_turn(("submit_tests", {"source": TESTS})),
    ])
    res = run_raise(run_copy, model)
    assert res[0]["passed"], res
    said = json.dumps(model.calls[-1]["messages"])  # the last call holds the whole session
    assert said.count("no more than the last tests did (0.40)") == 2  # 0.20 and 0.40 refused, then let through
    assert next(scores) == (0.6, [], 5)  # the third try was accepted after two refusals, never run a fourth time


def test_a_caller_chosen_id_given_twice_must_not_make_two_records():
    from kodoku.burn import contract_check
    S = {"type": "string", "minLength": 1, "maxLength": 8}
    c = {"organ": "maps", "rules": [], "links": [], "baseline": [], "tools": [
        {"name": "create_layer", "description": "d", "read_only": False, "needs_confirmation": False, "rules": [],
         "input_schema": {"type": "object", "properties": {"layer_id": S, "title": S}, "required": ["layer_id", "title"],
                          "additionalProperties": False},
         "output_schema": {"type": "object", "properties": {"layer_id": S}, "required": ["layer_id"]}},
        {"name": "list_layers", "description": "d", "read_only": True, "needs_confirmation": False, "rules": [],
         "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
         "output_schema": {"type": "object", "properties": {"layers": {"type": "array", "items": {
             "type": "object", "properties": {"layer_id": S, "title": S, "id": {"type": "string"}}}}}}}]}

    dup = ('def create_layer(store, *, layer_id, title):\n    store.put("layer", {"layer_id": layer_id, "title": title})\n'
           '    return {"layer_id": layer_id}\n'
           'def list_layers(store):\n    return {"layers": store.all("layer")}\n')
    ok = dup.replace('store.put("layer", {', 'store.put("layer", {"id": layer_id, ')
    assert "called twice with the same layer_id" in " ".join(contract_check(c, dup))
    assert contract_check(c, ok) == []  # the second call replaces the first


def test_tests_that_reach_into_the_store_are_refused():
    from kodoku.burn import check_tests
    src = TESTS + '''

def test_finder_r_001_seeded():
    organ = new_organ()
    organ.store.put("person", {"name": "A"})
'''
    assert any("may read organ.store but not change it (.put)" in p for p in check_tests(src, ["HOSPITAL-R-001", "FINDER-R-001"]))


def test_an_implementer_that_stops_saying_the_tests_are_wrong_disputes_them(tmp_path):
    from kodoku.llm import text_turn
    run = approved_run(tmp_path)
    said = "These two tests cannot pass: FINDER-R-001 only says a matching report merges, nothing more than that."
    model = ScriptedModel([
        tool_turn(("submit_contract", CONTRACT)),
        tool_turn(("submit_tests", {"source": TESTS})),
        tool_turn(("submit_implementation", {"source": BUGGY_IMPL})),  # refused: two tests fail
        text_turn(said),                                                # it stops instead of disputing
        tool_turn(("submit_tests", {"source": TESTS})),                 # the writer reads the rule, keeps its tests
        tool_turn(("submit_implementation", {"source": IMPL})),
    ])
    res = run_raise(run, model, mutant_limit=6, threshold=0.5, budget=Budget(max_nudges=0))
    assert res[0]["passed"] is True, res
    back = json.dumps(model.calls[4]["messages"])
    assert model.calls[4]["system"].startswith("You write the spec tests") and "only says a matching report" in back
    log = json.loads((run / "raise" / "people" / "log.json").read_text(encoding="utf-8"))
    assert [x["step"] for x in log][:5] == ["contract", "tests", "implement", "tests", "implement"]
    assert log[2]["outcome"] == "no-tool-use" and len(log[2]["disputed"]) == 2


def test_strengthening_goes_on_while_the_score_still_rises(run_copy, monkeypatch):
    shutil.rmtree(run_copy / "raise")
    base = {"tests_pass": True, "failing_tests": [], "failure_detail": "", "vacuous_rules": [], "mutants_total": 40,
            "survivors": ["line 9: Eq -> NotEq"], "threshold": 0.5}
    scores = iter([0.30, 0.38, 0.47, 0.49, 0.9])

    class Rep:
        def __init__(self, s):
            self.mutation_score, self.passed = s, s >= 0.5
            self.d = {**base, "mutation_score": s, "passed": self.passed}

        def as_dict(self):
            return self.d

    monkeypatch.setattr(raising, "burn", lambda *a, **k: Rep(next(scores)))
    monkeypatch.setattr(raising, "mutation_run", lambda *a, **k: (1.0, [], 40))
    model = ScriptedModel([tool_turn(("submit_contract", CONTRACT)), tool_turn(("submit_tests", {"source": TESTS})),
                           tool_turn(("submit_implementation", {"source": IMPL}))]
                          + [tool_turn(("submit_tests", {"source": TESTS}))] * 3)
    res = run_raise(run_copy, model)
    log = json.loads((run_copy / "raise" / "people" / "log.json").read_text(encoding="utf-8"))
    # two usual rounds, a third because 0.38 -> 0.47 still rose, none after 0.47 -> 0.49
    assert [x["mutation_score"] for x in log if x["step"] == "burn"] == [0.30, 0.38, 0.47, 0.49]
    assert res[0]["passed"] is False and len(model.calls) == 6


def test_a_test_the_schema_refuses_goes_back_to_its_writer_by_itself(tmp_path, monkeypatch):
    # On a real raise the refused input (a 101-character email) came up only with the real code, so the writer's
    # check on the empty code missed it; that miss is reproduced here.
    real = raising._null_check
    monkeypatch.setattr(raising, "_null_check", lambda c, src: [] if "long_ward" in src else real(c, src))
    run = approved_run(tmp_path)
    long_ward = TESTS + '''

@given(st.just("W" * 41))
def test_hospital_r_001_long_ward_is_admitted(ward):
    assert new_organ().call("admit_patient", name="Ana", ward=ward)["id"]
'''
    model = ScriptedModel([
        tool_turn(("submit_contract", CONTRACT)),
        tool_turn(("submit_tests", {"source": long_ward})),     # passes its checks: it fails on the empty code too
        tool_turn(("submit_implementation", {"source": IMPL})),  # accepted: the broken test is disputed by itself
        tool_turn(("submit_tests", {"source": TESTS})),          # the writer drops it
    ])
    res = run_raise(run, model, mutant_limit=6, threshold=0.5)
    assert res[0]["passed"] is True, res
    told = json.dumps(model.calls[3]["messages"])
    assert "breaks before it reaches any code" in told and "test_hospital_r_001_long_ward_is_admitted" in told


def test_the_assistant_is_told_the_field_of_the_jar_not_crisis_response(run_copy):
    # any projects can be put in a jar; the prompt follows the jar's field
    (run_copy / "run.json").write_text(json.dumps({"field": "note-taking"}), encoding="utf-8")
    gw = open_app(run_copy)
    assert gw.field == "note taking"
    model = ScriptedModel([tool_turn(("submit_answer", {"answer": "Nothing to report.", "used_tools": []}))])
    ask(gw, model, "Anything new?", lambda m: False)
    system = json.dumps(model.calls[0])
    assert "a note taking app" in system and "crisis" not in system and "coordinator" not in system


def test_a_round_that_catches_fewer_bugs_goes_back_to_the_best_tests(run_copy, monkeypatch):
    # real raise: 0.45, then a strengthen round whose pair caught 0.175, and the worse pair was what got written
    shutil.rmtree(run_copy / "raise")
    base = {"tests_pass": True, "failing_tests": [], "failure_detail": "", "vacuous_rules": [], "mutants_total": 40,
            "survivors": ["line 9: Eq -> NotEq"], "threshold": 0.5}
    scores = iter([0.45, 0.175, 0.40])

    class Rep:
        def __init__(self, s):
            self.mutation_score, self.passed = s, s >= 0.5
            self.d = {**base, "mutation_score": s, "passed": self.passed}

        def as_dict(self):
            return self.d

    monkeypatch.setattr(raising, "burn", lambda *a, **k: Rep(next(scores)))
    monkeypatch.setattr(raising, "mutation_run", lambda *a, **k: (1.0, [], 40))
    second, third = TESTS + "\n# round two\n", TESTS + "\n# round three\n"
    model = ScriptedModel([tool_turn(("submit_contract", CONTRACT)), tool_turn(("submit_tests", {"source": TESTS})),
                           tool_turn(("submit_implementation", {"source": IMPL})),
                           tool_turn(("submit_tests", {"source": second})), tool_turn(("submit_tests", {"source": third}))])
    res = run_raise(run_copy, model)
    d = run_copy / "raise" / "people"
    log = json.loads((d / "log.json").read_text(encoding="utf-8"))
    assert [x.get("went_back_to") for x in log if x["step"] == "burn"] == [None, 0.45, 0.45]
    assert json.loads((d / "burn.json").read_text(encoding="utf-8"))["mutation_score"] == 0.45
    assert (d / "test_organ.py").read_text(encoding="utf-8") == TESTS
    assert res[0]["passed"] is False and res[0]["mutation_score"] == 0.45


def test_a_part_with_many_functions_gets_mutants_in_every_one():
    from kodoku.burn import mutant_count
    src = "\n".join(f"def f{i}(store, *, x):\n    if x > {i}:\n        return x + 1\n    return x - 1\n" for i in range(30))
    n = mutant_count(src, 40)
    assert n == 90  # three per function, not the 40 that left most tools of a large part untested
    hit = {label.split(":")[0] for label, _ in mutants(src, n)}
    assert len(hit) == 90 and mutant_count(src, 0) == 0 and mutant_count("def f():\n    return 1\n", 40) == 40
    one_each = {int(label.split(" ")[1].rstrip(":")) // 5 for label, _ in mutants(src, 30)}
    assert len(one_each) == 30  # with fewer mutants than that, each function still gets one first


def test_an_agents_turns_grow_with_the_contract():
    """A test writer for a 40-tool contract stopped at 140 tool calls on a real raise; 40 turns suit 10 tools."""
    from kodoku.agent import Budget
    from kodoku.raising import sized
    base = Budget(max_turns=40)
    assert sized(base, {"tools": [{}] * 10}).max_turns == 40
    assert sized(base, {"tools": [{}] * 40}).max_turns == 100
    assert sized(Budget(max_turns=200), {"tools": [{}] * 40}).max_turns == 200  # never less than asked for
