"""Automate end to end: two raised organs in real worker processes, an approved plan with one AI capability,
a scripted model that reads and proposes, and a person who approves or rejects through the real queue."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import timedelta

import pytest
from test_links import FINDER, FINDER_IMPL, HOSPITAL, HOSPITAL_IMPL, approved_plan, write_target

from kodoku import automate as A
from kodoku.audit import verify_chain
from kodoku.fuse import open_app
from kodoku.judge import plan_sha256
from kodoku.llm import ScriptedModel, tool_turn

CAP = {"id": "CAP-sighting-match", "plain": "Match hospital admissions to missing people",
       "sources": [{"organ": "finder", "rules": ["FINDER-R-001"]}, {"organ": "hospital", "rules": ["HOSPITAL-R-001"]}],
       "mode": "ai-assisted with human confirmation", "mode_reason": "names are messy",
       "touches_personal_records": True, "overlap": True}
PLAIN = dict(CAP, id="CAP-admit", mode="deterministic", overlap=False,
             sources=[{"organ": "hospital", "rules": ["HOSPITAL-R-001"]}])
MATCH = {"record": {"name": "Ana", "ward": "W3"}}


@pytest.fixture
def run(tmp_path):
    r = tmp_path / "run"
    (r / "judge").mkdir(parents=True)
    plan = approved_plan([])
    plan["capabilities"] = [CAP, PLAIN]
    plan["approval"]["plan_sha256"] = plan_sha256(plan)
    (r / "judge" / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    write_target(r / "raise", HOSPITAL, HOSPITAL_IMPL, plan_sha256(plan))
    write_target(r / "raise", FINDER, FINDER_IMPL, plan_sha256(plan))
    gw = open_app(r, who="setup")
    gw.organs["finder"].call("report_missing", name="Ana")
    gw.organs["finder"].call("report_missing", name="Ben")
    gw.organs["hospital"].call("admit", name="Ana", ward="W3")
    gw.close()
    return r


def reads_then(*proposals, finish=True):
    turns = [tool_turn(("read_tool", {"name": "finder__missing", "arguments": {}})),
             tool_turn(("read_tool", {"name": "hospital__list_admissions", "arguments": {}}))]
    turns += [tool_turn(("propose_change", p)) for p in proposals]
    if finish:
        turns.append(tool_turn(("finish_job", {"summary": "matched admissions to missing people"})))
    return turns


def proposal(**kw):
    return {"tool": "finder__take_person", "arguments": MATCH, "why": "Ana is missing and was admitted to W3",
            "evidence": [1, 2], **kw}


def test_only_ai_capabilities_with_served_parts_become_jobs(run):
    plan = json.loads((run / "judge" / "plan.json").read_text("utf-8"))
    assert [j["capability"] for j in A.jobs(plan, {"finder", "hospital"})] == ["CAP-sighting-match"]
    assert A.jobs(plan, {"finder"}) == []  # hospital not served: the job cannot see what it needs


def test_a_job_proposes_and_a_person_approves_once(run):
    model = ScriptedModel(reads_then(proposal()))
    (res,) = A.run_automate(run, model)
    assert res.outcome == "finished" and res.proposed == ["P-0001"] and res.reads == 2
    gw, q = open_app(run, who="review"), A.open_queue(run)
    try:
        (p,) = q.all("pending")
        assert p["tool"] == "finder__take_person" and len(p["evidence"]) == 2
        # nothing changed yet: the AI cannot change records
        assert gw.organs["finder"].call("missing")["still_missing"] == ["Ana", "Ben"]
        assert A.approve(gw, q, "P-0001", "")["status"] == "refused"  # say who you are
        r = A.approve(gw, q, "P-0001", "Coordinator A")
        assert r["status"] == "done" and r["result"] == {"matched": True}
        assert gw.organs["finder"].call("missing") == {"still_missing": ["Ben"], "found": [["Ana", "W3"]]}
        again = A.approve(gw, q, "P-0001", "Coordinator A")
        assert again["status"] == "refused" and "is done" in again["detail"]
        assert q.get("P-0001")["decided_by"] == "Coordinator A"
    finally:
        gw.close()
        q.close()
    chk = verify_chain(run / "live" / "audit.jsonl")
    assert chk["ok"]
    lines = [json.loads(x) for x in (run / "live" / "audit.jsonl").read_text("utf-8").splitlines()]
    assert any(x["tool"] == "finder__take_person" and x["outcome"] == "ok P-0001 approved by Coordinator A"
               for x in lines)


def test_the_job_cannot_change_records_or_cite_what_it_did_not_read(run):
    model = ScriptedModel([
        tool_turn(("read_tool", {"name": "finder__take_person", "arguments": MATCH})),  # a write, refused
        tool_turn(("read_tool", {"name": "finder__missing", "arguments": {}})),
        tool_turn(("propose_change", proposal(tool="finder__missing", arguments={}))),  # changes nothing
        tool_turn(("propose_change", proposal(arguments={"record": {"ward": "W3"}}))),  # bad arguments
        tool_turn(("propose_change", proposal(evidence=[1, 2]))),  # read 2 never happened
        tool_turn(("propose_change", proposal(tool="nowhere__x"))),
        tool_turn(("propose_change", proposal(evidence=[1]))),
        tool_turn(("propose_change", proposal(evidence=[1]))),  # the same again, still waiting
        tool_turn(("finish_job", {"summary": "s"})),
    ])
    (res,) = A.run_automate(run, model)
    said = [str(c["messages"][-1]["content"]) for c in model.calls[1:]]
    assert "changes records; propose it with propose_change" in said[0]
    assert "changes nothing; only propose tools that change records" in said[2]
    assert "arguments do not fit finder__take_person" in said[3]
    assert "evidence [2] is not a read you made" in said[4]
    assert "no tool 'nowhere__x'" in said[5]
    assert "queued as P-0001" in said[6]
    assert "P-0001 already proposes exactly this" in said[7]
    assert res.proposed == ["P-0001"]


def test_a_proposal_whose_reads_changed_is_stale_and_runs_nothing(run):
    A.run_automate(run, ScriptedModel(reads_then(proposal())))
    gw, q = open_app(run, who="review"), A.open_queue(run)
    try:
        gw.organs["hospital"].call("admit", name="Cara", ward="W1")  # admissions changed since the AI looked
        r = A.approve(gw, q, "P-0001", "Coordinator A")
        assert r["status"] == "stale" and "hospital__list_admissions answers differently" in r["detail"]
        assert gw.organs["finder"].call("missing")["still_missing"] == ["Ana", "Ben"]
        assert q.get("P-0001")["status"] == "stale"
        assert A.approve(gw, q, "P-0001", "Coordinator A")["status"] == "refused"
    finally:
        gw.close()
        q.close()


def test_a_rejection_is_remembered_and_blocks_the_same_proposal(run):
    A.run_automate(run, ScriptedModel(reads_then(proposal())))
    q = A.open_queue(run)
    assert A.reject(q, "P-0001", "Coordinator A", "")["status"] == "refused"  # say why
    assert A.reject(q, "P-0001", "Coordinator A", "Ana in W3 is a different Ana, born 1990")["status"] == "rejected"
    assert A.reject(q, "P-0001", "Coordinator A", "again")["status"] == "refused"
    q.close()
    model = ScriptedModel(reads_then(proposal()))
    (res,) = A.run_automate(run, model)
    assert "different Ana, born 1990" in model.calls[0]["messages"][0]["content"]
    assert "a person rejected exactly this as P-0001: Ana in W3 is a different Ana" in \
        str(model.calls[3]["messages"][-1]["content"])
    assert res.proposed == []


def test_proposals_expire(run):
    A.run_automate(run, ScriptedModel(reads_then(proposal())), ttl=timedelta(seconds=0))
    gw, q = open_app(run, who="review"), A.open_queue(run)
    try:
        assert q.all("pending") == [] and q.get("P-0001")["status"] == "expired"
        assert A.approve(gw, q, "P-0001", "Coordinator A")["status"] == "refused"
        assert gw.organs["finder"].call("missing")["still_missing"] == ["Ana", "Ben"]
    finally:
        gw.close()
        q.close()


def test_a_proposal_edited_in_the_queue_is_not_run(run):
    A.run_automate(run, ScriptedModel(reads_then(proposal())))
    db = sqlite3.connect(run / "live" / "proposals.sqlite")
    db.execute("UPDATE proposals SET arguments = ? WHERE id = 'P-0001'",
               (json.dumps({"record": {"name": "Ben", "ward": "W3"}}),))
    db.commit()
    db.close()
    gw, q = open_app(run, who="review"), A.open_queue(run)
    try:
        r = A.approve(gw, q, "P-0001", "Coordinator A")
        assert r["status"] == "failed" and "changed after it was made" in r["detail"]
        assert gw.organs["finder"].call("missing")["still_missing"] == ["Ana", "Ben"]
    finally:
        gw.close()
        q.close()


def test_two_people_approving_at_once_run_it_once(run):
    A.run_automate(run, ScriptedModel(reads_then(proposal())))
    gw = open_app(run, who="review")
    results = []

    def go(who):
        q = A.open_queue(run)
        try:
            results.append(A.approve(gw, q, "P-0001", who)["status"])
        finally:
            q.close()

    ts = [threading.Thread(target=go, args=(f"person {i}",)) for i in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    try:
        assert sorted(results).count("done") == 1 and len(results) == 4
        lines = (run / "live" / "audit.jsonl").read_text("utf-8")
        assert lines.count("approved by") == 1
    finally:
        gw.close()


def test_a_broken_audit_log_stops_approvals(run):
    A.run_automate(run, ScriptedModel(reads_then(proposal())))
    log = run / "live" / "audit.jsonl"
    log.write_text(log.read_text("utf-8").replace("setup", "someone else", 1) if log.exists() else "x\n",
                   encoding="utf-8")
    gw, q = open_app(run, who="review"), A.open_queue(run)
    try:
        if not gw.audit_problem:  # setup wrote no audit lines through the organs; break the file directly
            log.write_text('{"not": "a chain"}\n', encoding="utf-8")
            gw.close()
            gw = open_app(run, who="review")
        r = A.approve(gw, q, "P-0001", "Coordinator A")
        assert r["status"] == "refused" and "audit log" in r["detail"]
        assert q.get("P-0001")["status"] == "pending"
    finally:
        gw.close()
        q.close()


def test_review_cli_lists_approves_and_rejects(run, capsys):
    from kodoku.cli import main
    A.run_automate(run, ScriptedModel(reads_then(proposal(), proposal(arguments={"record": {"name": "Ben"}},
                                                                      evidence=[1]))))
    assert main(["review", str(run)]) == 0
    out = capsys.readouterr().out
    assert "P-0001  [pending]  CAP-sighting-match" in out and "2 waiting for a person" in out
    assert main(["review", str(run), "--reject", "P-0002", "--by", "C", "--note", "Ben was not admitted"]) == 0
    assert main(["review", str(run), "--approve", "P-0001", "--by", "C"]) == 0
    assert "done: finder__take_person ran" in capsys.readouterr().out
    assert main(["review", str(run), "--all"]) == 0
    out = capsys.readouterr().out
    assert "[done]" in out and "[rejected]" in out and "note: Ben was not admitted (C)" in out


def test_the_claim_is_taken_once_even_when_both_saw_it_pending(run):
    A.run_automate(run, ScriptedModel(reads_then(proposal())))
    q1, q2 = A.open_queue(run), A.open_queue(run)
    try:
        assert q1.claim("P-0001", "first") is True
        assert q2.claim("P-0001", "second") is False
    finally:
        q1.close()
        q2.close()
    # the race inside approve: this reviewer read the proposal as pending, then someone else claimed it
    A.run_automate(run, ScriptedModel(reads_then(proposal(arguments={"record": {"name": "Ben"}}, evidence=[1]))))
    gw, q = open_app(run, who="review"), A.open_queue(run)
    try:
        seen = q.get("P-0002")
        other = A.open_queue(run)
        assert other.claim("P-0002", "someone else")
        other.close()
        q.get = lambda pid: seen if pid == "P-0002" else None  # what this reviewer saw a moment ago
        r = A.approve(gw, q, "P-0002", "Coordinator A")
        assert r["status"] == "refused" and "nothing was run" in r["detail"]
        assert gw.organs["finder"].call("missing")["still_missing"] == ["Ana", "Ben"]
    finally:
        gw.close()
        q.close()


def test_a_large_read_comes_in_pages_and_the_proposal_says_what_the_ai_saw(run):
    gw = open_app(run, who="setup")
    for i in range(900):  # three pages or more
        gw.organs["finder"].call("report_missing", name=f"Person number {i:04d} with a long name")
    gw.close()
    model = ScriptedModel([
        tool_turn(("read_tool", {"name": "finder__missing", "arguments": {}})),
        tool_turn(("read_more", {"read": 1, "part": 2})),
        tool_turn(("read_more", {"read": 1, "part": 99})),
        tool_turn(("read_tool", {"name": "hospital__list_admissions", "arguments": {}})),
        tool_turn(("propose_change", proposal())),
        tool_turn(("finish_job", {"summary": "s"})),
    ])
    A.run_automate(run, model)
    said = [str(c["messages"][-1]["content"]) for c in model.calls[1:]]
    assert "read 1, page 1 of " in said[0] and "call read_more with read 1 and part 2" in said[0]
    assert len(said[0]) < 20000 and "[cut:" not in said[0]  # nothing is cut off unseen
    assert "read 1, page 2 of " in said[1]
    assert "read 1 has pages 1 to" in said[2]
    q = A.open_queue(run)
    try:
        (p,) = q.all("pending")
        k = len(p["evidence"])
        assert k == 2 and p["evidence"][0]["seen"].startswith("pages 1, 2 of ") and p["evidence"][1]["seen"] == "all"
        assert "(the AI saw pages 1, 2 of " in A.render(p)
    finally:
        q.close()


def test_background_reads_are_audited_and_refused_without_an_audit_line(run):
    gw = open_app(run, who="automate")
    try:
        A._read(gw, "finder__missing", {})
        lines = [json.loads(x) for x in gw.audit_path.read_text("utf-8").splitlines()]
        assert lines[-1]["tool"] == "finder__missing" and lines[-1]["outcome"] == "read"
        gw.audit = lambda *a: False
        with pytest.raises(A.Rejected, match="without an audit line"):
            A._read(gw, "finder__missing", {})
    finally:
        gw.close()


def test_a_review_that_died_half_way_is_shown_as_unknown_and_never_run_again(run):
    q = A.open_queue(run)
    try:
        p = q.add("CAP-x", "finder__take_person", {}, "w", [], A.timedelta(hours=1))
        assert q.claim(p["id"], "Asha")
        assert q.get(p["id"])["status"] == "approved-running"  # still working
        q.db.execute("UPDATE proposals SET decided_at = ?", (A._iso(A._now() - A.timedelta(minutes=30)),))
        q.all()
        assert q.get(p["id"])["status"] == "unknown" and not q.claim(p["id"], "Asha")
    finally:
        q.close()


def test_a_read_that_breaks_while_approving_does_not_leave_the_proposal_half_approved(run):
    gw, q = open_app(run, who="review"), A.open_queue(run)
    try:
        p = q.add("CAP-x", "finder__take_person", {"record": {"name": "A"}}, "w",
                  [{"tool": "finder__missing", "arguments": {}, "result_sha": "0"}], A.timedelta(hours=1))
        gw.organs["finder"].tools["missing"]["output_schema"] = {"type": "object", "required": ["nope"]}
        assert A.approve(gw, q, p["id"], "Asha")["status"] == "stale"
        assert q.get(p["id"])["status"] == "stale"
    finally:
        q.close()
        gw.close()


def test_the_reviewer_sees_the_whole_change_and_no_hidden_text(run):
    q = A.open_queue(run)
    try:
        p = q.add("CAP-x", "t__x", {"note": "a" * 900 + "END"}, "why\x1b[2J\nP-0099  [done]", [], A.timedelta(hours=1))
        shown = A.render(p)
        assert "END" in shown and "\x1b" not in shown and "\\u001b" in shown
        assert not any(x.startswith("P-0099") for x in shown.splitlines())
    finally:
        q.close()


def test_a_change_to_no_ones_data_runs_by_policy_through_the_same_checks(run, monkeypatch):
    from kodoku import fuse
    tool = {"read_only": False, "needs_confirmation": False, "input_schema": {"properties": {"ward": {}}}}
    job = {"mode": "ai", "touches_personal_records": False}
    assert A.runs_by_policy(job, tool)
    assert not A.runs_by_policy(dict(job, mode="ai-assisted with human confirmation"), tool)
    assert not A.runs_by_policy(dict(job, touches_personal_records=True), tool)
    assert not A.runs_by_policy(job, dict(tool, input_schema={"properties": {"record": {"properties": {"name": {}}}}}))
    # the plan's flags say plain ai and no personal records, and the tool is taken as holding none
    real_jobs = A.jobs
    monkeypatch.setattr(A, "jobs", lambda plan, served: [dict(j, mode="ai", touches_personal_records=False)
                                                         for j in real_jobs(plan, served)])
    monkeypatch.setattr(fuse, "asks_a_person", lambda t: False)
    model = ScriptedModel(reads_then(proposal()))
    (res,) = A.run_automate(run, model)
    assert res.proposed == ["P-0001"]
    assert "P-0001 ran by policy: done" in json.dumps(model.calls[-1]["messages"])
    q, gw = A.open_queue(run), open_app(run, who="check")
    try:
        p = q.get("P-0001")
        assert p["status"] == "done" and p["decided_by"] == "policy"
        assert gw.organs["finder"].call("missing")["found"] == [["Ana", "W3"]]
    finally:
        q.close()
        gw.close()
    lines = (run / "live" / "audit.jsonl").read_text("utf-8")
    assert "ok P-0001 approved by policy" in lines


def test_a_change_to_a_persons_record_still_waits_for_a_person(run):
    (res,) = A.run_automate(run, ScriptedModel(reads_then(proposal())))  # CAP-sighting-match touches people
    q = A.open_queue(run)
    try:
        assert [p["id"] for p in q.all("pending")] == ["P-0001"]
    finally:
        q.close()


def test_a_proposal_whose_reads_are_malformed_fails_and_does_not_stay_running(run):
    gw, q = open_app(run, who="review"), A.open_queue(run)
    try:
        p = q.add("CAP-x", "finder__take_person", {"record": {"name": "A"}}, "w",
                  [{"tool": "finder__missing", "arguments": {}}], A.timedelta(hours=1))
        out = A.approve(gw, q, p["id"], "Asha")
        assert out["status"] == "failed" and "not in the shape" in out["detail"]
        assert q.get(p["id"])["status"] == "failed"
    finally:
        q.close()
        gw.close()
