import copy
import json

import pytest

from kodoku.drain import _write_json, empty_dossier
from kodoku.jar import Organ
from kodoku.judge import (
    JudgeError, answer_judge, check_plan, load_run, parse_baseline, require_approved, run_judge,
)
from kodoku.llm import ScriptedModel, text_turn, tool_turn
from kodoku.judge import _tool_name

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
        "links": [],
        "unlinked": [],
        "baseline_checks": [
            {"target": "people", "baseline_rule": "BL-01", "status": "gap", "note": "no OAuth", "fix": "add OIDC"},
            {"target": "people", "baseline_rule": "BL-02", "status": "gap", "note": "plaintext", "fix": "encrypt"}],
        "decision_records": [{"id": "DR-001", "decision": "fuse finder and hospital", "reason": "same people",
                              "evidence": ["FINDER-R-001", "HOSPITAL-R-001"]},
                             {"id": "DR-002", "decision": "do not carry the one-year expiry", "reason": "the new "
                              "registry sets expiry per record", "evidence": ["FINDER-R-002"]}],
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
    (lambda p: p["decision_records"].pop(1), "in no decision record, so nothing says why they are lost"),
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
    assert any(e.startswith("objection OBJ-1-2 has no response: ") and "put_responses" in e for e in errs)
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
    revised["capabilities"][0]["mode_reason"] += " Merges follow the stricter of the two rules."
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


# --- links: the revived targets must work together as one body ------------------------------

def linked_plan():
    """finder and hospital kept as two targets, joined by one link."""
    p = good_plan()
    p["organs"][0].update(fate="keep", into=None)
    p["organs"][1].update(fate="keep", into=None)
    p["baseline_checks"] = [{"target": t, "baseline_rule": b, "status": "met", "note": "n", "fix": ""}
                            for t in ("finder", "hospital") for b in ("BL-01", "BL-02")]
    p["links"] = [{"id": "LINK-admission-answers-search", "plain": "A hospital admission answers a missing-person record",
                   "from": "hospital", "to": "finder", "carries": "Person",
                   "from_rules": ["HOSPITAL-R-001"], "to_rules": ["FINDER-R-001"],
                   "mode": "ai-assisted with human confirmation", "mode_reason": "a wrong match misleads a family",
                   "touches_personal_records": True}]
    return p


def test_linked_plan_passes(baseline):
    assert check_plan(linked_plan(), DOSSIERS, baseline, []) == []


def test_two_targets_with_no_link_are_not_one_body(baseline):
    p = linked_plan()
    p["links"] = []
    errs = check_plan(p, DOSSIERS, baseline, [])
    assert errs == ["the targets do not form one connected body: finder | hospital. Add links between these "
                    "groups, or list a target under unlinked with the reason"]
    p["unlinked"] = [{"target": "hospital", "reason": "hands nothing on", "evidence": ["HOSPITAL-R-001"]}]
    assert check_plan(p, DOSSIERS, baseline, []) == []  # standing alone is allowed when the plan says why


def link_mutate(fn):
    p = linked_plan()
    fn(p)
    return p


@pytest.mark.parametrize("change, expected", [
    (lambda p: p["links"][0].update(to="gone"), "to 'gone' is not a kept organ or fuse target"),
    (lambda p: p["links"][0].update(to="hospital"), "not hospital to itself"),
    (lambda p: p["links"][0].update(carries="Shelter"), "not a shared entity"),
    (lambda p: p["links"][0].update(from_rules=["FINDER-R-001"]), "belongs to finder, which is not part of hospital"),
    (lambda p: p["links"][0].update(to_rules=["FINDER-E-001"]), "'FINDER-E-001' is not a rule ID"),
    (lambda p: p["links"][0].update(mode="ai"), "hands on personal records"),
    (lambda p: p["organs"][1].update(lost_rules=["HOSPITAL-R-001"]), "is listed as lost, so it cannot ground a link"),
    (lambda p: p["links"].append(dict(p["links"][0])), "appears twice"),
    (lambda p: p["links"].append(dict(p["links"][0], id="LINK-b")), "already hands Person to finder"),
    (lambda p: p["unlinked"].append({"target": "finder", "reason": "r", "evidence": ["FINDER-R-001"]}),
     "finder is listed as unlinked but has links"),
    (lambda p: p["unlinked"].append({"target": "nowhere", "reason": "r", "evidence": ["FINDER-R-001"]}),
     "unlinked 'nowhere' is not a kept organ"),
    (lambda p: p["unlinked"].extend([{"target": "hospital", "reason": "r", "evidence": ["HOSPITAL-R-001"]}] * 2),
     "unlinked hospital is listed twice"),
    (lambda p: p["unlinked"].extend([{"target": "x", "reason": "r", "evidence": ["NOPE-1"]}]),
     "'NOPE-1' is not an ID in any dossier"),
])
def test_bad_links_are_refused(baseline, change, expected):
    errs = check_plan(link_mutate(change), DOSSIERS, baseline, [])
    assert any(expected in e for e in errs), errs


def test_link_components_ignore_direction():
    from kodoku.judge import link_components
    ln = lambda a, b: {"from": a, "to": b}  # noqa: E731
    assert link_components(["a", "b", "c", "d"], [ln("a", "b"), ln("c", "b")]) == [["a", "b", "c"], ["d"]]
    assert link_components(["a", "b", "c"], [ln("a", "b"), ln("b", "c"), ln("x", "a")]) == [["a", "b", "c"]]


def test_a_person_can_remove_a_link_or_change_its_mode(baseline):
    from kodoku.judge import _apply_edits
    p, records = linked_plan(), []
    assert _apply_edits(p, [{"link": "LINK-admission-answers-search", "mode": "deterministic", "reason": "exact"}],
                        "B", records) == []
    assert p["links"][0]["mode"] == "deterministic" and "mode ai-assisted with human confirmation -> deterministic" \
        in records[0]["decision"]
    assert _apply_edits(p, [{"link": "LINK-admission-answers-search", "remove": True, "reason": "wrong"}],
                        "B", records) == []
    assert p["links"] == [] and records[1]["decision"].endswith("removed (hospital -> finder)")
    assert any("one connected body" in e for e in check_plan(p, DOSSIERS, baseline, []))  # the person sees why
    assert _apply_edits(p, [{"link": "LINK-gone", "remove": True, "reason": "r"},
                            {"link": "LINK-x", "reason": "r"}], "B", records) == ["edit 1: unknown link",
                                                                                 "edit 2: unknown link"]
    p = linked_plan()
    assert _apply_edits(p, [{"link": "LINK-admission-answers-search", "mode": "magic", "reason": "r"}], "B", []) == \
        ["edit 1: a link edit needs remove true or a valid mode"]


def piece_script():
    """The Judge builds the plan a section at a time, is told what is missing, puts it, and submits nothing."""
    g = good_plan()
    sm = g["shared_model"]
    first = [
        tool_turn(("put_capabilities", {"items": g["capabilities"]})),
        tool_turn(("put_organs", {"items": g["organs"][:2]})),  # forgets the dropped organ
        tool_turn(("put_shared_entities", {"items": sm["entities"]})),
        tool_turn(("put_shared_mappings", {"items": sm["mappings"][:2]}),
                  ("put_shared_mappings", {"items": sm["mappings"][2:]})),
        tool_turn(("put_shared_conflicts", {"items": sm["conflicts"]})),
        tool_turn(("put_baseline_checks", {"items": g["baseline_checks"]})),
        tool_turn(("put_decision_records", {"items": g["decision_records"]})),
        tool_turn(("submit_plan", {})),
        tool_turn(("put_organs", {"items": g["organs"][2:]})),
        tool_turn(("view_draft", {})),
        tool_turn(("submit_plan", {})),
    ]
    critic = [tool_turn(("submit_objections", {"objections": [
        {"target": "CAP-find-people", "objection": "names differ in length", "evidence": ["HOSPITAL-E-001"]}]}))]
    changed = dict(g["capabilities"][0], plain="Match a missing-person report to a hospital admission, by hand")
    revise = [
        tool_turn(("put_capabilities", {"items": [changed]})),
        tool_turn(("put_responses", {"items": [{"objection": "OBJ-1-1", "response": "changed",
                                                 "reason": "a person now confirms every match"}]})),
        tool_turn(("submit_plan", {})),
    ]
    return ScriptedModel(first + critic + revise + [tool_turn(("submit_objections", {"objections": []}))])


def test_judge_builds_the_plan_piece_by_piece(run_dir, tmp_path):
    (tmp_path / "security.md").write_text(BASELINE_MD, encoding="utf-8")
    model = piece_script()
    s = run_judge(run_dir, model, tmp_path / "security.md")
    assert s["waiting_for_human"] and s["status"] == "draft" and s["check_errors"] == []
    assert "organ gone has no fate" in str(model.calls[8]["messages"][-1]["content"])
    assert "capabilities: 1" in str(model.calls[10]["messages"][-1]["content"])
    plan = json.loads((run_dir / "judge" / "plan.json").read_text(encoding="utf-8"))
    assert [o["organ"] for o in plan["organs"]] == ["finder", "hospital", "gone"]
    assert len(plan["shared_model"]["mappings"]) == 3
    # the revision changed one capability in place and kept everything else from the first draft
    assert len(plan["capabilities"]) == 1 and plan["capabilities"][0]["plain"].endswith("by hand")
    assert [dict(r, by="judge") for r in good_plan()["decision_records"]] == plan["decision_records"]
    assert plan["objections"][0]["response"] == "changed"
    # the revision round was told the draft already held the plan
    assert "draft already holds your current plan" in model.calls[13]["messages"][0]["content"]


def test_plan_draft_put_remove_and_limits():
    from kodoku.agent import ToolFailure
    from kodoku.judge import PlanDraft, draft_tools
    d = PlanDraft()
    assert d.put("organs", good_plan()["organs"]) == "organs: 3 items (3 added, 0 replaced)"
    again = dict(good_plan()["organs"][0], reason="changed")
    assert d.put("organs", [again]) == "organs: 3 items (0 added, 1 replaced)"
    assert d.items("organs")[0]["reason"] == "changed"
    assert d.remove("organs", ["gone", "nope"]) == "organs: removed 1, 2 left; no item had key ['nope']"
    m = good_plan()["shared_model"]["mappings"][0]
    d.put("shared_model.mappings", [m])
    assert d.remove("shared_model.mappings", ["finder|FINDER-E-001|full_name"]).startswith("shared_model.mappings: removed 1")
    many = [dict(m, field=f"f{i}") for i in range(2000)]
    for i in range(0, 2000, 500):
        d.put("shared_model.mappings", many[i:i + 500])
    with pytest.raises(ToolFailure, match="at most 2000"):
        d.put("shared_model.mappings", [dict(m, field="one-more")])
    assert len(d.items("shared_model.mappings")) == 2000  # a refused call keeps nothing
    names = {t.name for t in draft_tools(d)}
    assert {"put_capabilities", "put_shared_mappings", "put_responses", "remove_items", "view_draft"} <= names
    start = good_plan()
    start["responses"] = [{"objection": "OBJ-1-1", "response": "kept", "reason": "x"}]
    assert PlanDraft(start).body["responses"] == [] and PlanDraft(start).body["organs"] == start["organs"]


def test_a_whole_plan_sent_at_once_is_still_schema_checked(run_dir, tmp_path):
    (tmp_path / "security.md").write_text(BASELINE_MD, encoding="utf-8")
    bad = good_plan()
    del bad["links"]
    model = ScriptedModel([tool_turn(("submit_plan", bad)), tool_turn(("submit_plan", good_plan())),
                           tool_turn(("submit_objections", {"objections": []}))])
    s = run_judge(run_dir, model, tmp_path / "security.md")
    assert s["waiting_for_human"]
    assert "links" in str(model.calls[1]["messages"][-1]["content"])


def test_a_wrong_mapping_entity_names_the_right_ids_once(baseline):
    from kodoku.agent import _grouped
    dossiers, base = DOSSIERS, baseline
    body = good_plan()
    for m in body["shared_model"]["mappings"][:2]:
        m["entity"] = "Person"  # the shared entity, where the organ's own entity ID belongs
    errs = check_plan(body, dossiers, base, [])
    msg = [e for e in errs if "mappings: entity must be" in e]
    assert msg and "FINDER-E-001" in msg[0] and "not 'Person'" in msg[0] and "goes in to" in msg[0]
    assert _grouped(["a", "b", "a", "a"]) == ["a (3 times)", "b"]


def test_baseline_ids_count_as_evidence_and_plan_ids_are_explained(baseline):
    p = good_plan()
    p["decision_records"][0]["evidence"] = ["FINDER-R-001", "BL-01"]
    assert check_plan(p, DOSSIERS, baseline, []) == []
    p["decision_records"][0]["evidence"] = ["BL-99", "CAP-find-people"]
    errs = check_plan(p, DOSSIERS, baseline, [])
    assert any("'BL-99' is not an ID in any dossier or in the baseline" in e for e in errs)
    assert any("'CAP-find-people' is an ID of the plan, not evidence" in e for e in errs)


def test_the_critic_may_cite_baseline_items(run_dir, tmp_path):
    (tmp_path / "security.md").write_text(BASELINE_MD, encoding="utf-8")
    model = ScriptedModel([
        tool_turn(("submit_plan", good_plan())),
        tool_turn(("submit_objections", {"objections": [
            {"target": "people", "objection": "x", "evidence": ["DR-001"]}]})),
        tool_turn(("submit_objections", {"objections": [
            {"target": "people", "objection": "no sign-in", "evidence": ["BL-01", "FINDER-R-001"]}]})),
        tool_turn(("put_responses", {"items": [{"objection": "OBJ-1-1", "response": "kept", "reason": "r"}]})),
        tool_turn(("submit_plan", {})),
        tool_turn(("submit_objections", {"objections": []})),
    ])
    s = run_judge(run_dir, model, tmp_path / "security.md")
    assert s["waiting_for_human"]
    assert "is an ID of the plan, not evidence" in str(model.calls[2]["messages"][-1]["content"])
    plan = json.loads((run_dir / "judge" / "plan.json").read_text(encoding="utf-8"))
    assert plan["objections"][0]["evidence"] == ["BL-01", "FINDER-R-001"]


def test_a_changed_answer_that_changed_nothing_is_refused(run_dir, tmp_path):
    (tmp_path / "security.md").write_text(BASELINE_MD, encoding="utf-8")
    run_judge(run_dir, judge_script(), tmp_path / "security.md")
    same = good_plan()
    same["responses"] = [{"objection": "OBJ-H-1", "response": "changed", "reason": "fixed it"}]
    real = good_plan()
    real["capabilities"][0]["mode_reason"] += " Merges follow the stricter of the two rules."
    real["responses"] = same["responses"]
    model = ScriptedModel([tool_turn(("submit_plan", same)), tool_turn(("submit_plan", real))])
    s = answer_judge(run_dir, {"action": "revise", "by": "C", "note": "explain the merge rule"}, model=model)
    assert s["waiting_for_human"]
    said = str(model.calls[1]["messages"][-1]["content"])
    assert "OBJ-H-1 is answered changed, but plan is the same as before this round" in said


def test_a_persons_revision_gets_one_more_critic_round(run_dir, tmp_path):
    (tmp_path / "security.md").write_text(BASELINE_MD, encoding="utf-8")
    run_judge(run_dir, judge_script(), tmp_path / "security.md")
    real = good_plan()
    real["capabilities"][0]["mode_reason"] += " Merges follow the stricter of the two rules."
    real["responses"] = [{"objection": "OBJ-H-1", "response": "changed", "reason": "added the merge rule"}]
    model = ScriptedModel([
        tool_turn(("submit_plan", real)),
        tool_turn(("submit_objections", {"objections": [
            {"target": "CAP-find-people", "objection": "the merge rule cites nothing", "evidence": ["HOSPITAL-E-001"]}]})),
    ])
    s = answer_judge(run_dir, {"action": "revise", "by": "C", "note": "explain the merge rule"}, model=model)
    assert s["waiting_for_human"] and len(model.calls) == 2  # the critic ran, and then it stopped
    plan = json.loads((run_dir / "judge" / "plan.json").read_text(encoding="utf-8"))
    ids = [o["id"] for o in plan["objections"]]
    assert len(ids) == len(set(ids))  # the new round's objections do not reuse earlier IDs
    new = [o for o in plan["objections"] if o["objection"] == "the merge rule cites nothing"]
    assert len(new) == 1 and new[0]["response"] == "open"  # shown to the person, not sent back again
    assert [h["by"] for h in plan["history"]][-3:] == ["C", "judge", "critic"]
    # a second revise still gets exactly one more round, with fresh IDs
    again = dict(real, responses=[{"objection": new[0]["id"], "response": "kept", "reason": "rule is cited in DR-1"},
                                  {"objection": "OBJ-H-2", "response": "kept", "reason": "already explained"}])
    model = ScriptedModel([tool_turn(("submit_plan", again)), tool_turn(("submit_objections", {"objections": [
        {"target": "CAP-find-people", "objection": "still thin", "evidence": ["HOSPITAL-E-001"]}]}))])
    answer_judge(run_dir, {"action": "revise", "by": "C", "note": "answer the critic"}, model=model)
    plan = json.loads((run_dir / "judge" / "plan.json").read_text(encoding="utf-8"))
    ids = [o["id"] for o in plan["objections"]]
    assert len(ids) == len(set(ids)) and len(model.calls) == 2


def test_a_revision_gets_the_items_it_needs_in_full_and_the_rest_in_brief():
    from kodoku.judge import BRIEF, focused_pack
    plan = good_plan()
    objs = [{"id": "OBJ-1-1", "target": plan["capabilities"][0]["id"], "objection": "x", "evidence": ["HOSPITAL-E-001"]}]
    pack = focused_pack(DOSSIERS, [], plan, objs)
    by = {x["id"]: x for org in pack["organs"] for k in ("rules", "entities") for x in org[k]}
    assert "ears" in by["FINDER-R-001"] and "ears" in by["HOSPITAL-R-001"]  # cited by the targeted capability
    assert "fields" in by["HOSPITAL-E-001"]  # cited by the objection
    assert by["FINDER-R-002"] == {"id": "FINDER-R-002", "brief": "THE SYSTEM SHALL expire records after one year"[:BRIEF]}
    assert "get_item" in pack["note"]
    # an objection about the whole plan does not pull every item in full
    whole = focused_pack(DOSSIERS, [], plan, [{"id": "OBJ-H-1", "target": "plan", "objection": "y", "evidence": []}])
    assert all("brief" in x for org in whole["organs"] for x in org["rules"])


def test_pages_hold_whole_items_and_say_where_the_rest_is():
    from kodoku.judge import page
    items = [{"id": i, "pad": "x" * 100} for i in range(50)]
    first = page(items, 0, limit=1000)
    head, body = first.split("\n", 1)
    got = json.loads(body)
    assert got == items[:len(got)] and 0 < len(got) < 50 and len(body) <= 1000
    assert head == f"items 0 to {len(got) - 1} of 50; call again with offset {len(got)} for the rest"
    seen, off = [], 0
    while True:  # walking the pages returns every item once, in order
        h, b = page(items, off, limit=1000).split("\n", 1)
        seen += json.loads(b)
        if "offset" not in h:
            break
        off = int(h.rsplit("offset ", 1)[1].split()[0])
    assert seen == items
    assert page([{"big": "y" * 5000}], 0, limit=100).startswith("items 0 to 0 of 1\n")  # one item always shows
    assert page(items, 99) == "offset 99 is past the end; there are 50 items" and page([], 0) == "0 items"


def test_the_critic_reads_mappings_through_view_plan_and_checks_a_persons_revision(run_dir, tmp_path):
    (tmp_path / "security.md").write_text(BASELINE_MD, encoding="utf-8")
    script = judge_script()
    run_judge(run_dir, script, tmp_path / "security.md")
    critic_prompt = script.calls[3]["messages"][0]["content"]
    first = json.dumps(good_plan()["shared_model"]["mappings"][0], ensure_ascii=False, separators=(",", ":"))
    assert first not in critic_prompt and '"mappings":3' in critic_prompt  # counted, not shown
    assert "view_plan shows any of them in full" in critic_prompt
    assert "view_plan" in [t["name"] for t in script.calls[3]["tools"]]
    real = good_plan()
    real["capabilities"][0]["mode_reason"] += " Merges follow the stricter of the two rules."
    real["responses"] = [{"objection": "OBJ-H-1", "response": "changed", "reason": "added the merge rule"}]
    model = ScriptedModel([
        tool_turn(("submit_plan", real)),
        tool_turn(("view_plan", {"section": "shared_model.mappings"})),
        tool_turn(("submit_objections", {"objections": []}))])
    answer_judge(run_dir, {"action": "revise", "by": "C", "note": "explain the merge rule"}, model=model)
    prompt = model.calls[1]["messages"][0]["content"]
    assert "This is the revision a person asked for" in prompt and "call get_item for any of them" in prompt
    shown = str(model.calls[2]["messages"][-1]["content"])
    assert "items 0 to" in shown and json.dumps(good_plan()["shared_model"]["mappings"][0], ensure_ascii=False) in shown


def test_a_failed_revision_keeps_the_plan_waiting_and_the_next_one_continues_from_its_work(run_dir, tmp_path):
    from kodoku.llm import ModelError
    (tmp_path / "security.md").write_text(BASELINE_MD, encoding="utf-8")
    run_judge(run_dir, judge_script(), tmp_path / "security.md")
    before = json.loads((run_dir / "judge" / "plan.json").read_text(encoding="utf-8"))
    cap = dict(good_plan()["capabilities"][0])
    cap["mode_reason"] += " Merges follow the stricter of the two rules."

    def dies(*_):
        raise ModelError("kiro-cli did not finish: TimeoutExpired")

    s = answer_judge(run_dir, {"action": "revise", "by": "C", "note": "explain the merge rule"},
                     model=ScriptedModel([tool_turn(("put_capabilities", {"items": [cap]})), dies]))
    assert s["waiting_for_human"] and "stopped before it was accepted" in s["prompt"]["last_error"]
    after = json.loads((run_dir / "judge" / "plan.json").read_text(encoding="utf-8"))
    assert after["capabilities"] == before["capabilities"]  # nothing unaccepted reached the plan
    assert after["history"][-1]["action"] == "failed"
    # sent back again: the draft starts from the unaccepted change, and the changed check compares with
    # the last accepted plan, so answering changed is accepted
    model = ScriptedModel([
        tool_turn(("put_responses", {"items": [{"objection": "OBJ-H-1", "response": "changed", "reason": "r"},
                                               {"objection": "OBJ-H-2", "response": "kept", "reason": "same"}]})),
        tool_turn(("submit_plan", {})),
        tool_turn(("submit_objections", {"objections": []}))])
    s = answer_judge(run_dir, {"action": "revise", "by": "C", "note": "continue"}, model=model)
    assert "continue from them" in model.calls[0]["messages"][0]["content"]
    assert s["waiting_for_human"] and not s["prompt"]["last_error"]
    plan = json.loads((run_dir / "judge" / "plan.json").read_text(encoding="utf-8"))
    assert plan["capabilities"][0]["mode_reason"] == cap["mode_reason"]


def test_the_approval_page_puts_each_lost_rule_with_its_reason_first(run_dir, tmp_path):
    (tmp_path / "security.md").write_text(BASELINE_MD, encoding="utf-8")
    run_judge(run_dir, judge_script(), tmp_path / "security.md")
    md = (run_dir / "judge" / "plan.md").read_text(encoding="utf-8")
    lost = md.index("## Lost rules (1)")
    assert md.index("## Before you approve") < md.index("## Dropped organs") < lost < md.index("## Organs")
    assert "- **FINDER-R-002** THE SYSTEM SHALL expire records after one year\n  - Why: DR-002: " in md
    assert "without a reason" not in md
    from kodoku.judge import render_plan_md
    plan = json.loads((run_dir / "judge" / "plan.json").read_text(encoding="utf-8"))
    plan["decision_records"] = [d for d in plan["decision_records"] if "FINDER-R-002" not in d["evidence"]]
    md = render_plan_md(plan, DOSSIERS)
    assert "## Lost rules (1): the new app will not do these. **1 without a reason**" in md
    assert "  - Why: **no reason given**" in md


def test_a_lost_rule_said_to_be_covered_by_a_capability_of_its_own_organ_is_refused(baseline):
    p = good_plan()
    p["decision_records"][1]["reason"] = "CAP-find-people covers the expiry"  # finder already feeds CAP-find-people
    errs = check_plan(p, DOSSIERS, baseline, [])
    assert any("DR-002 names CAP-find-people for rules it lists as lost" in e for e in errs)
    p["decision_records"][1]["reason"] = "CAP-find-people-later is another plan"  # a longer id is not the same id
    assert check_plan(p, DOSSIERS, baseline, []) == []


def test_an_unfinished_draft_is_kept_continued_from_and_dropped_once_accepted(run_dir, tmp_path):
    (tmp_path / "security.md").write_text(BASELINE_MD, encoding="utf-8")
    g = good_plan()
    stopped = ScriptedModel([tool_turn(("put_organs", {"items": g["organs"]}))])  # then the replies run out
    s = run_judge(run_dir, stopped, tmp_path / "security.md")
    wip = run_dir / "judge" / "draft-wip.json"
    assert not s["waiting_for_human"] and json.loads(wip.read_text(encoding="utf-8"))["body"]["organs"] == g["organs"]
    again = ScriptedModel([tool_turn(("submit_plan", g)), tool_turn(("submit_objections", {"objections": []}))])
    s = run_judge(run_dir, again, tmp_path / "security.md", restart=True)
    assert s["waiting_for_human"] and "An earlier attempt was stopped" in json.dumps(again.calls[0]["messages"])
    assert not wip.exists()  # done with: a later restart starts afresh


def test_checks_of_a_target_that_is_gone_are_named_once_and_removed_in_one_call(baseline):
    from kodoku.agent import ToolFailure
    from kodoku.judge import PlanDraft, draft_tools
    p = good_plan()
    stale = [dict(b, target="old-intake") for b in p["baseline_checks"]]
    p["baseline_checks"] += stale
    errs = check_plan(p, DOSSIERS, baseline, [])
    assert [e for e in errs if "old-intake" in e] == [
        "2 baseline checks name 'old-intake', which is not a kept organ or fuse target; remove them all with "
        'remove_items section baseline_checks where {"target": "old-intake"}']
    d = PlanDraft(p)
    remove = {t.name: t for t in draft_tools(d)}["remove_items"]
    assert remove.handler({"section": "baseline_checks", "where": {"target": "old-intake"}}) == \
        "baseline_checks: removed 2, 2 left"
    assert check_plan(d.body, DOSSIERS, baseline, []) == []
    with pytest.raises(ToolFailure, match="keys or where"):
        remove.handler({"section": "baseline_checks"})


def test_the_critic_sees_decisions_and_checks_short_and_reads_them_in_full_on_request():
    from kodoku.judge import plan_overview
    p = good_plan()
    p["decision_records"][1]["reason"] = "a long reason " * 50
    v = plan_overview(p)
    assert v["capabilities"] == p["capabilities"] and v["organs"] == p["organs"]
    assert v["decision_records"][1] == {"id": "DR-002", "decision": p["decision_records"][1]["decision"][:160],
                                        "cites": len(p["decision_records"][1]["evidence"])}
    assert "a long reason" not in json.dumps(v)
    assert v["baseline_checks"]["count"] == len(p["baseline_checks"])
    assert v["baseline_checks"]["gaps"] == [f"{b['target']}/{b['baseline_rule']}" for b in p["baseline_checks"]
                                            if b["status"] == "gap"]


def test_evidence_too_large_to_send_in_full_goes_to_the_first_draft_short(run_dir, tmp_path, monkeypatch):
    from kodoku import judge
    (tmp_path / "security.md").write_text(BASELINE_MD, encoding="utf-8")
    monkeypatch.setattr(judge, "FULL_PACK_CHARS", 10)
    model = ScriptedModel([tool_turn(("submit_plan", good_plan())), tool_turn(("submit_objections", {"objections": []}))])
    assert run_judge(run_dir, model, tmp_path / "security.md")["waiting_for_human"]
    first = json.dumps(model.calls[0]["messages"], ensure_ascii=False)
    assert '\\"brief\\":' in first and "call get_item for any of them in full" in first


def test_a_mapping_for_an_organ_with_no_entities_says_how_to_take_it_out(baseline):
    """The code-review run: the Judge mapped fields of an organ whose dossier lists no entities, was refused, and
    stalled because it did not know a wrong item could be removed. The refusal now names the exact call."""
    from kodoku.judge import PlanDraft, draft_tools
    dossiers = {**DOSSIERS, "bare": dossier("bare", [], [])}
    body = good_plan()
    body["organs"].append({"organ": "bare", "fate": "keep", "into": None, "reason": "r", "evidence": [], "lost_rules": []})
    wrong = {"organ": "bare", "entity": "BARE-E-001", "field": "title", "to": "Person.name"}
    body["shared_model"]["mappings"].append(wrong)
    errs = [e for e in check_plan(body, dossiers, baseline, []) if "BARE-E-001" in e]
    assert errs and "it has none" in errs[0]
    assert 'remove_items section "shared_model.mappings" keys ["bare|BARE-E-001|title"]' in errs[0]
    d = PlanDraft(body)
    (rm,) = [t for t in draft_tools(d) if t.name == "remove_items"]
    rm.handler({"section": "shared_model.mappings", "keys": ["bare|BARE-E-001|title"]})
    assert wrong not in d.body["shared_model"]["mappings"]
    assert not [e for e in check_plan(d.body, dossiers, baseline, []) if "BARE-E-001" in e]


def test_a_stuck_judge_gets_one_retry_from_a_draft_code_repaired(run_dir, tmp_path):
    """The code-review run: a mapping of an entity the organ does not have, an agent that gave up. Code removes
    what points at nothing, the agent gets one more try from the repaired draft, and the history says so."""
    (tmp_path / "security.md").write_text(BASELINE_MD, encoding="utf-8")
    g = good_plan()
    bogus = {"organ": "hospital", "entity": "HOSPITAL-E-009", "field": "title", "to": "Person.name"}
    puts = [tool_turn((_tool_name(s), {"items": items})) for s, items in (
        ("capabilities", g["capabilities"]), ("organs", g["organs"]), ("shared_model.entities", g["shared_model"]["entities"]),
        ("shared_model.mappings", g["shared_model"]["mappings"] + [bogus]),
        ("shared_model.conflicts", g["shared_model"]["conflicts"]), ("baseline_checks", g["baseline_checks"]),
        ("decision_records", g["decision_records"]))]
    from kodoku.agent import Budget
    gave_up = [text_turn("I cannot remove that entry.")] * (Budget().max_nudges + 1)
    model = ScriptedModel(puts + [tool_turn(("submit_plan", {}))] + gave_up
                          + [tool_turn(("submit_plan", {})), tool_turn(("submit_objections", {"objections": []}))])
    s = run_judge(run_dir, model, tmp_path / "security.md")
    assert s["waiting_for_human"] and s["check_errors"] == []
    retry = model.calls[len(puts) + 1 + len(gave_up)]["messages"][0]["content"]
    assert "Code removed 1 items" in retry and "hospital|HOSPITAL-E-009|title" in retry
    plan = json.loads((run_dir / "judge" / "plan.json").read_text(encoding="utf-8"))
    assert bogus not in plan["shared_model"]["mappings"] and len(plan["shared_model"]["mappings"]) == 3
    assert any(h["action"] == "repaired the draft" for h in plan.get("history", []) + s.get("history", []))


def test_a_judge_that_fails_twice_still_ends_the_run(run_dir, tmp_path):
    (tmp_path / "security.md").write_text(BASELINE_MD, encoding="utf-8")
    g = good_plan()
    from kodoku.agent import Budget
    stuck = [text_turn("stuck")] * (Budget().max_nudges + 1)
    model = ScriptedModel([tool_turn(("put_organs", {"items": g["organs"]}))] + stuck + stuck)
    s = run_judge(run_dir, model, tmp_path / "security.md")
    assert "did not produce an accepted plan" in s["failure"]


def test_what_every_agent_reads_assumes_no_one_field():
    """The code-review jar was planned as a crisis app: the default baseline named coordinators and field
    reporters, and the Judge's instructions spoke of a coordinator. Nothing every jar reads may assume one field."""
    import re
    from pathlib import Path
    from kodoku import judge, raising
    root = Path(__file__).resolve().parents[1]
    texts = {"security.md": (root / ".kiro/steering/security.md").read_text("utf-8"),
             "product.md": (root / ".kiro/steering/product.md").read_text("utf-8"),
             "JUDGE_SYSTEM": judge.JUDGE_SYSTEM, "CRITIC": getattr(judge, "CRITIC_SYSTEM", ""),
             **{n: v for n, v in vars(raising).items() if n.isupper() and isinstance(v, str) and len(v) > 200}}
    for name, text in texts.items():
        assert not re.search(r"\b(coordinators?|field reporters?|responders?)\b", text, re.I), name


def test_the_judge_is_told_the_jars_field(run_dir, tmp_path):
    (tmp_path / "security.md").write_text(BASELINE_MD, encoding="utf-8")
    model = ScriptedModel([tool_turn(("submit_plan", good_plan())), tool_turn(("submit_objections", {"objections": []}))])
    run_judge(run_dir, model, tmp_path / "security.md")
    assert "The field of these projects, as the jar names it: crisis-test." in model.calls[0]["messages"][0]["content"]
