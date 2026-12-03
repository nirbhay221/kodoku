"""The loss check: a second reader reads each lost rule against the reason the plan gives for losing it."""

from __future__ import annotations

import json

from kodoku import judge, losses
from kodoku.agent import Budget
from kodoku.judge import run_judge
from kodoku.llm import ScriptedModel, tool_turn
from test_judge import BASELINE_MD, DOSSIERS, good_plan, run_dir  # noqa: F401  (fixture)


def fits(*verdicts):
    return tool_turn(("submit_fits", {"fits": [{"n": n, "rule_does": f"rule {n} does a thing", "verdict": v}
                                               for n, v in enumerate(verdicts, 1)]}))


def test_a_reason_about_something_else_becomes_one_objection_per_decision(tmp_path):
    plan = good_plan()  # FINDER-R-002 (expire records after a year) is lost by DR-002
    model = ScriptedModel([fits("does_not_fit")])
    objs, seen = losses.check_losses(plan, DOSSIERS, model, Budget(), tmp_path)
    assert seen == {"read": 1, "misfits": 1, "unread": 0, "detail": []}
    assert objs == [{"target": "DR-002", "evidence": ["FINDER-R-002"], "objection": (
        "A second reader found that the reason of DR-002 does not fit 1 of the rules it loses: FINDER-R-002 (rule 1 "
        "does a thing). Keep each one in the capability that does it, or give it a reason about what it does.")}]
    shown = json.dumps(model.calls[0]["messages"])
    assert "THE SYSTEM SHALL expire records after one year" in shown and "DR-002" in shown and "per record" in shown
    # read once: the same rule with the same reason is not asked again
    again, seen = losses.check_losses(plan, DOSSIERS, ScriptedModel([]), Budget(), tmp_path)
    assert again == objs and seen["read"] == 1
    # a new reason is read again
    plan["decision_records"][1]["reason"] = "the new registry asks for an expiry date on every record instead"
    assert losses.check_losses(plan, DOSSIERS, ScriptedModel([fits("fits")]), Budget(), tmp_path)[0] == []


def test_a_rule_the_reader_could_not_read_is_counted_never_taken_as_a_fit(tmp_path):
    objs, seen = losses.check_losses(good_plan(), DOSSIERS, ScriptedModel([]), Budget(), tmp_path)
    assert objs == [] and seen["read"] == 0 and seen["unread"] == 1
    assert "1 lost rules were not read against their reason" in seen["detail"]


def test_the_judge_must_answer_a_misfit_reason(run_dir, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(judge, "check_losses", losses.check_losses)  # the real one, not the stub of conftest
    (tmp_path / "security.md").write_text(BASELINE_MD, encoding="utf-8")
    answered = good_plan()
    answered["decision_records"][1]["reason"] = "records carry their own expiry date, set when they are made"
    answered["responses"] = [{"objection": "OBJ-1-1", "response": "changed", "reason": "the reason now says why"}]
    model = ScriptedModel([
        tool_turn(("submit_plan", good_plan())),
        tool_turn(("submit_objections", {"objections": []})),  # the critic finds nothing
        fits("does_not_fit"),                                    # the loss check does
        tool_turn(("submit_plan", answered)),
        tool_turn(("submit_objections", {"objections": []})),
        fits("fits"),
    ])
    s = run_judge(run_dir, model, tmp_path / "security.md")
    assert s["waiting_for_human"]
    plan = json.loads((run_dir / "judge" / "plan.json").read_text(encoding="utf-8"))
    obj = plan["objections"][0]
    assert obj["id"] == "OBJ-1-1" and obj["target"] == "DR-002" and obj["response"] == "changed"
    assert "1 lost rules read, 1 with a reason that does not fit" in plan["history"][1]["note"]
    assert "1 lost rules read, 0 with a reason that does not fit" in plan["history"][3]["note"]
    assert "OBJ-1-1" in json.dumps(model.calls[3]["messages"])  # the Judge was shown the objection


def test_a_loss_objection_is_answered_only_by_keeping_the_rule_rewriting_its_reason_or_arguing_it():
    from kodoku.judge import unanswered_losses
    before = good_plan()
    obj = {"id": "OBJ-1-1", "target": "DR-002", "evidence": ["FINDER-R-002"], "response": "open", "reason": "",
           "objection": losses.LOSS_OBJECTION + "DR-002 does not fit 1 of the rules it loses: ..."}
    cap = before["capabilities"][0]["id"]

    def answered(reason, change=None):
        after = good_plan()
        after["responses"] = [{"objection": "OBJ-1-1", "response": "kept", "reason": reason}]
        if change:
            change(after)
        return unanswered_losses(before, after, [obj])
    # "already moved" while it is still lost: untrue
    assert answered(f"already moved, it is in {cap}") == [
        f"OBJ-1-1: the answer names {cap}, but FINDER-R-002 is not in its sources and is still lost; put it in that "
        "capability's sources, or answer about it truthfully"]
    # nothing done, nothing said about the rule
    assert "FINDER-R-002 is still lost for the same reason" in answered("fine as it is")[0]
    # argued by name, or the reason rewritten: accepted
    assert answered("FINDER-R-002 expired records for a host that no longer exists; nobody relied on it") == []
    assert answered("x", lambda a: a["decision_records"][1].update(reason="records carry their own expiry")) == []
    # a critic's own objection is not this kind
    assert unanswered_losses(before, good_plan(), [dict(obj, objection="names differ")]) == []


def test_when_the_critic_fails_the_loss_checks_objections_still_reach_the_person(run_dir, tmp_path, monkeypatch):  # noqa: F811
    from kodoku.llm import ModelError
    monkeypatch.setattr(judge, "check_losses", losses.check_losses)

    def down(*_):
        raise ModelError("the prompt does not fit")
    (tmp_path / "security.md").write_text(BASELINE_MD, encoding="utf-8")
    s = run_judge(run_dir, ScriptedModel([tool_turn(("submit_plan", good_plan())), down, fits("does_not_fit")]),
                  tmp_path / "security.md")
    assert s["waiting_for_human"]
    plan = json.loads((run_dir / "judge" / "plan.json").read_text(encoding="utf-8"))  # passes the plan's schema
    assert [(o["id"], o["target"], o["response"]) for o in plan["objections"]] == [("OBJ-1-1", "DR-002", "open")]
    assert "1 with a reason that does not fit" in plan["history"][-1]["note"]


def test_a_plan_every_check_passed_is_approved_by_policy(run_dir, tmp_path, monkeypatch):  # noqa: F811
    from kodoku.judge import require_approved
    monkeypatch.setattr(judge, "check_losses", losses.check_losses)
    (tmp_path / "security.md").write_text(BASELINE_MD, encoding="utf-8")
    model = ScriptedModel([tool_turn(("submit_plan", good_plan())), tool_turn(("submit_objections", {"objections": []})),
                           fits("fits")])
    s = run_judge(run_dir, model, tmp_path / "security.md", auto_approve=True)
    assert not s["waiting_for_human"] and s["status"] == "approved"
    plan = require_approved(run_dir / "judge" / "plan.json")  # Raise's own gate takes it
    assert plan["approval"]["by"] == "policy" and plan["history"][-1]["note"].startswith("every check passed")


def test_a_plan_with_anything_open_waits_for_a_person_and_says_why(run_dir, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(judge, "check_losses", losses.check_losses)
    (tmp_path / "security.md").write_text(BASELINE_MD, encoding="utf-8")
    # one round only: the loss check's objection is still open when the plan reaches the person
    model = ScriptedModel([tool_turn(("submit_plan", good_plan())), tool_turn(("submit_objections", {"objections": []})),
                           fits("does_not_fit")])
    s = run_judge(run_dir, model, tmp_path / "security.md", auto_approve=True, rounds=1)
    assert s["waiting_for_human"] and s["status"] == "draft"
    why = s["prompt"]["not_approved_by_policy"]
    assert why == ["1 open objections", "the loss check found 1 reasons that do not fit and 0 rules it could not read"]
    plan = json.loads((run_dir / "judge" / "plan.json").read_text(encoding="utf-8"))
    assert plan["history"][-1]["by"] == "policy" and plan["history"][-1]["action"] == "not approved"



def test_a_loss_check_that_could_not_read_never_approves(run_dir, tmp_path, monkeypatch):  # noqa: F811
    from kodoku.llm import ModelError
    monkeypatch.setattr(judge, "check_losses", losses.check_losses)

    def down(*_):
        raise ModelError("Kiro is down")
    (tmp_path / "security.md").write_text(BASELINE_MD, encoding="utf-8")
    model = ScriptedModel([tool_turn(("submit_plan", good_plan())), tool_turn(("submit_objections", {"objections": []})),
                           down])
    s = run_judge(run_dir, model, tmp_path / "security.md", auto_approve=True)
    assert s["waiting_for_human"] and s["status"] == "draft"
    assert s["prompt"]["not_approved_by_policy"] == [
        "the loss check found 0 reasons that do not fit and 1 rules it could not read"]
