import copy
import json

import pytest

from kodoku.drain import _write_json, empty_dossier
from kodoku.jar import Organ
from kodoku.judge import (
    JudgeError, answer_judge, check_plan, load_run, parse_baseline, require_approved, run_judge,
)
from kodoku.llm import ScriptedModel, tool_turn

SHA = "a" * 40


def src(file, a, b, quote):
    return {"file": file, "lines": [a, b], "quote": quote, "commit": SHA}


def dossier(organ, rules, entities, status="complete"):
    d = empty_dossier(Organ(organ, f"https://example.org/{organ}"))
    d.update(status=status, commit=SHA if status != "unreachable" else None,
             stages_done=["fetch", "license", "inventory", "index", "deps", "assess", "verify"] if status != "unreachable" else [],
             purpose=f"{organ} purpose" if status != "unreachable" else None, rules=rules, entities=entities)
    d["license"]["detected"] = ["Apache-2.0"] if status != "unreachable" else []
    if status != "unreachable":
        d["assessor"] = {"provider": "scripted", "model": "m", "settings": {}, "prompt_sha256": "0" * 64,
                         "outcome": "submitted", "detail": "", "rounds": 1, "turns": 1, "tool_calls": 1,
                         "usage": {}, "cached": False}
    return d


def rule(id_, ears, file="a.py"):
    return {"id": id_, "ears": ears, "sources": [src(file, 1, 2, "def x():")], "confidence": "medium", "evidence": ["code"]}


DOSSIERS = {
    "finder": dossier("finder", [
        rule("FINDER-R-001", "WHEN a report matches an existing person THE SYSTEM SHALL merge the two records"),
        rule("FINDER-R-002", "THE SYSTEM SHALL expire records after one year"),
    ], [{"id": "FINDER-E-001", "name": "Person", "fields": [{"name": "full_name", "type": "string"},
                                                         {"name": "age", "type": "int"}],
         "sources": [src("p.py", 1, 3, "class Person")]}]),
    "hospital": dossier("hospital", [
        rule("HOSPITAL-R-001", "WHEN a patient is admitted THE SYSTEM SHALL record name and ward"),
    ], [{"id": "HOSPITAL-E-001", "name": "Patient", "fields": [{"name": "name", "type": "varchar(80)"}],
         "sources": [src("m.php", 4, 9, "class Patient")]}]),
    "gone": dossier("gone", [], [], status="unreachable"),
}

BASELINE_MD = """# Baseline
## Identity
- Sign-in through OAuth 2.1.
## Data
- Personal data is encrypted at rest.
"""


def good_plan():
    return {
        "capabilities": [
            {"id": "CAP-find-people", "plain": "Match a missing-person report to a hospital admission",
             "sources": [{"organ": "finder", "rules": ["FINDER-R-001"], "comparison": "merges on name match"},
                         {"organ": "hospital", "rules": ["HOSPITAL-R-001"], "comparison": "records admissions only"}],
             "mode": "ai-assisted with human confirmation", "mode_reason": "a wrong merge hides a person",
             "touches_personal_records": True}],
        "organs": [
            {"organ": "finder", "fate": "fuse", "into": "people", "reason": "same people", "evidence": ["FINDER-E-001"], "lost_rules": ["FINDER-R-002"]},
            {"organ": "hospital", "fate": "fuse", "into": "people", "reason": "same people", "evidence": ["HOSPITAL-E-001"], "lost_rules": []},
            {"organ": "gone", "fate": "drop", "into": None, "reason": "unreachable", "evidence": [], "lost_rules": []},
        ],
        "shared_model": {
            "entities": [{"name": "Person", "standards": [{"field": "name", "to": "pfif-1.4:person.full_name"}],
                          "fields": [{"name": "name", "type": "text", "meaning": "full name"},
                                                       {"name": "age", "type": "int", "meaning": "age in years"}]}],
            "mappings": [{"organ": "finder", "entity": "FINDER-E-001", "field": "full_name", "to": "Person.name"},
                         {"organ": "finder", "entity": "FINDER-E-001", "field": "age", "to": "Person.age"},
                         {"organ": "hospital", "entity": "HOSPITAL-E-001", "field": "name", "to": "Person.name"}],
            "unmapped": [],
            "conflicts": [{"what": "name length", "versions": {"finder": "unbounded", "hospital": "80 chars"},
                           "resolution": "unbounded", "reason": "names are long in some languages"}]},
        "baseline_checks": [
            {"target": "people", "baseline_rule": "BL-01", "status": "gap", "note": "no OAuth", "fix": "add OIDC"},
            {"target": "people", "baseline_rule": "BL-02", "status": "gap", "note": "plaintext", "fix": "encrypt"}],
        "decision_records": [{"id": "DR-001", "decision": "fuse finder and hospital", "reason": "same people",
                              "evidence": ["FINDER-R-001", "HOSPITAL-R-001"]}],
        "responses": [],
    }


@pytest.fixture
def baseline(tmp_path):
    p = tmp_path / "security.md"
    p.write_text(BASELINE_MD, encoding="utf-8")
    return parse_baseline(p)


@pytest.fixture
def run_dir(tmp_path):
    r = tmp_path / "runs" / "20261121T000000Z"
    r.mkdir(parents=True)
    for organ, d in DOSSIERS.items():
        (r / organ).mkdir()
        _write_json(r / organ / "dossier.json", d)
    _write_json(r / "run.json", {"run_id": r.name, "field": "crisis-test",
                                 "organs": [{"id": o, "status": d["status"]} for o, d in DOSSIERS.items()]})
    return r


def test_baseline_parsing(baseline):
    assert [b["id"] for b in baseline] == ["BL-01", "BL-02"]
    assert baseline[1] == {"id": "BL-02", "section": "Data", "text": "Personal data is encrypted at rest."}


def test_good_plan_passes(baseline):
    assert check_plan(good_plan(), DOSSIERS, baseline, []) == []


def mutate(fn):
    p = good_plan()
    fn(p)
    return p


@pytest.mark.parametrize("change, expected", [
    (lambda p: p["organs"].pop(), "organ gone has no fate"),
    (lambda p: p["organs"].append(copy.deepcopy(p["organs"][0])), "more than one fate"),
    (lambda p: p["organs"][2].update(fate="keep"), "unreachable, so its fate can only be drop"),
    (lambda p: p["organs"][1].update(fate="keep", into=None), "has only one organ"),
    (lambda p: [o.update(into="finder") for o in p["organs"][:2]], "same name as an organ"),
    (lambda p: p["organs"][1].update(into=None), "has no 'into' target"),
    (lambda p: p["organs"][2].update(into="people"), "'into' must be null"),
    (lambda p: p["organs"][0].update(lost_rules=[]), "FINDER-R-002 (finder) is in no capability"),
    (lambda p: p["organs"][0].update(lost_rules=["FINDER-R-002", "FINDER-R-001"]), "both covered by a capability and listed as lost"),
    (lambda p: p["organs"][0].update(lost_rules=["FINDER-R-002", "HOSPITAL-R-001"]), "is not a rule of finder"),
    (lambda p: p["capabilities"][0].update(mode="ai"), "touches personal records"),
    (lambda p: p["capabilities"][0].update(mode="ai", touches_personal_records=False), "merge, delete or expose"),
    (lambda p: p["capabilities"][0]["sources"][0].update(rules=["FINDER-R-999"]), "not a rule ID"),
    (lambda p: p["capabilities"][0]["sources"][0].update(rules=["HOSPITAL-R-001"]), "belongs to hospital"),
    (lambda p: p["capabilities"][0]["sources"][0].pop("comparison"), "needs a comparison"),
    (lambda p: p["shared_model"]["mappings"].pop(), "HOSPITAL-E-001.name (hospital) is neither mapped"),
    (lambda p: p["shared_model"]["mappings"][0].update(to="Person.nickname"), "no such shared field"),
    (lambda p: p["shared_model"]["mappings"][0].update(field="ssn"), "has no field 'ssn'"),
    (lambda p: p["shared_model"]["mappings"].append(dict(p["shared_model"]["mappings"][0])), "more than once"),
    (lambda p: p["baseline_checks"].pop(), "1 baseline checks are missing"),
    (lambda p: p["baseline_checks"][0].update(fix=" "), "has no fix"),
    (lambda p: p["baseline_checks"][0].update(target="finder"), "not a kept organ or fuse target"),
    (lambda p: p["baseline_checks"][0].update(baseline_rule="BL-77"), "unknown item BL-77"),
    (lambda p: p["decision_records"][0].update(evidence=["MADE-UP-1"]), "not an ID in any dossier"),
    (lambda p: p["decision_records"].append(dict(p["decision_records"][0])), "IDs repeat"),
])
def test_check_plan_catches(baseline, change, expected):
    errs = check_plan(mutate(change), DOSSIERS, baseline, [])
    assert any(expected in e for e in errs), errs


def test_objections_must_all_be_answered(baseline):
    open_ = [{"id": "OBJ-1-1"}, {"id": "OBJ-1-2"}]
    p = good_plan()
    p["responses"] = [{"objection": "OBJ-1-1", "response": "kept", "reason": "x"},
                      {"objection": "OBJ-9-9", "response": "changed", "reason": "y"}]
    errs = check_plan(p, DOSSIERS, baseline, open_)
    assert "objection OBJ-1-2 has no response" in errs
    assert "response to OBJ-9-9, which is not an open objection" in errs


def test_judge_refuses_invalid_dossiers(run_dir, tmp_path):
    bad = json.loads((run_dir / "finder" / "dossier.json").read_text(encoding="utf-8"))
    bad["rules"][0]["confidence"] = "certain"
    _write_json(run_dir / "finder" / "dossier.json", bad)
    with pytest.raises(JudgeError, match="refusing to plan"):
        load_run(run_dir)


def judge_script():
    broken = good_plan()
    broken["organs"].pop()  # forgets an organ: code sends it back
    revised = good_plan()
    revised["responses"] = [{"objection": "OBJ-1-1", "response": "kept", "reason": "hospital data is the ground truth"}]
    return ScriptedModel([
        tool_turn(("get_item", {"id": "FINDER-R-001"})),
        tool_turn(("submit_plan", broken)),
        tool_turn(("submit_plan", good_plan())),
        # critic round 1
        tool_turn(("submit_objections", {"objections": [
            {"target": "CAP-find-people", "objection": "names differ in length", "evidence": ["HOSPITAL-E-001"]}]})),
        # judge revision
        tool_turn(("submit_plan", revised)),
        # critic round 2
        tool_turn(("submit_objections", {"objections": []})),
    ])


def test_judge_full_flow_with_critic_and_approval(run_dir, tmp_path):
    (tmp_path / "security.md").write_text(BASELINE_MD, encoding="utf-8")
    model = judge_script()
    s = run_judge(run_dir, model, tmp_path / "security.md")
    assert s["waiting_for_human"] and s["status"] == "draft" and s["check_errors"] == []
    # the code check sent the forgotten organ back to the Judge
    assert "organ gone has no fate" in str(model.calls[2]["messages"][-1]["content"])
    plan = json.loads((run_dir / "judge" / "plan.json").read_text(encoding="utf-8"))
    assert plan["objections"][0]["id"] == "OBJ-1-1" and plan["objections"][0]["response"] == "kept"
    assert plan["capabilities"][0]["overlap"] is True
    assert [n["target"] for n in plan["license_notes"]] == ["people"]
    with pytest.raises(JudgeError, match="not approved"):
        require_approved(run_dir / "judge" / "plan.json")

    # bad answers are explained and the run keeps waiting
    s = answer_judge(run_dir, {"action": "approve"})
    assert s["waiting_for_human"] and "say who you are" in s["prompt"]["last_error"]

    s = answer_judge(run_dir, {"action": "approve", "by": "Coordinator A"})
    assert not s["waiting_for_human"] and s["status"] == "approved"
    plan = require_approved(run_dir / "judge" / "plan.json")
    assert plan["approval"]["by"] == "Coordinator A"
    assert (run_dir / "judge" / "plan.md").read_text(encoding="utf-8").count("Approved by Coordinator A") == 1

    # tampering after approval is caught by the Raise gate
    plan["organs"][0]["fate"] = "keep"
    (run_dir / "judge" / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    with pytest.raises(JudgeError, match="changed after it was approved"):
        require_approved(run_dir / "judge" / "plan.json")

    with pytest.raises(JudgeError, match="finished"):
        answer_judge(run_dir, {"action": "approve", "by": "Coordinator A"})
    with pytest.raises(JudgeError, match="already exists"):
        run_judge(run_dir, judge_script(), tmp_path / "security.md")


def test_human_edit_that_breaks_the_plan_blocks_approval(run_dir, tmp_path):
    (tmp_path / "security.md").write_text(BASELINE_MD, encoding="utf-8")
    run_judge(run_dir, judge_script(), tmp_path / "security.md")
    s = answer_judge(run_dir, {"action": "edit", "by": "B", "edits": [
        {"organ": "hospital", "fate": "keep", "reason": "hospital keeps its own service"}]})
    assert s["waiting_for_human"]
    assert any("has only one organ" in e for e in s["check_errors"])
    s = answer_judge(run_dir, {"action": "approve", "by": "B"})
    assert s["waiting_for_human"] and "cannot approve" in s["prompt"]["last_error"]
    plan = json.loads((run_dir / "judge" / "plan.json").read_text(encoding="utf-8"))
    human = [d for d in plan["decision_records"] if d["by"] == "human:B"]
    assert human and human[0]["id"] == "DR-H001" and "hospital: fuse people -> keep" in human[0]["decision"]


def test_human_can_send_the_plan_back(run_dir, tmp_path):
    (tmp_path / "security.md").write_text(BASELINE_MD, encoding="utf-8")
    run_judge(run_dir, judge_script(), tmp_path / "security.md")
    revised = good_plan()
    revised["responses"] = [{"objection": "OBJ-H-1", "response": "changed", "reason": "added a reason"}]
    s = answer_judge(run_dir, {"action": "revise", "by": "C", "note": "explain the merge rule"},
                     model=ScriptedModel([tool_turn(("submit_plan", revised))]))
    assert s["waiting_for_human"]
    plan = json.loads((run_dir / "judge" / "plan.json").read_text(encoding="utf-8"))
    human_obj = [o for o in plan["objections"] if o["id"] == "OBJ-H-1"][0]
    assert human_obj["response"] == "changed" and "C: explain" in human_obj["objection"]


def test_reject_ends_the_run_and_keeps_a_draft(run_dir, tmp_path):
    (tmp_path / "security.md").write_text(BASELINE_MD, encoding="utf-8")
    run_judge(run_dir, judge_script(), tmp_path / "security.md")
    s = answer_judge(run_dir, {"action": "reject", "by": "D", "note": "wrong jar"})
    assert not s["waiting_for_human"] and s["status"] == "draft"
    plan = json.loads((run_dir / "judge" / "plan.json").read_text(encoding="utf-8"))
    assert plan["history"][-1]["action"] == "rejected"


def test_judge_failure_is_reported(run_dir, tmp_path):
    (tmp_path / "security.md").write_text(BASELINE_MD, encoding="utf-8")
    s = run_judge(run_dir, ScriptedModel([]), tmp_path / "security.md")
    assert not s["waiting_for_human"] and s["status"] == "failed" and "model-error" in s["failure"]
