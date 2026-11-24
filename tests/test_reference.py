"""D1: the hand-raised PFIF organ, end to end through Fuse, Live and Heartbeat with no real model."""

import json
import shutil
from pathlib import Path

import pytest

from kodoku.burn import check_tests, contract_check
from kodoku.fuse import open_app
from kodoku.heartbeat import beat
from kodoku.live import ask
from kodoku.llm import ScriptedModel, tool_turn
from kodoku.organ_runtime import ALLOWED_IMPORTS, code_problems, signature_problems
from kodoku.raising import verify_lock

HOME = Path(__file__).resolve().parents[1] / "reference"
ORGAN = HOME / "raise" / "pfif"


@pytest.fixture
def app_dir(tmp_path):
    shutil.copytree(HOME / "raise", tmp_path / "raise")
    return tmp_path


def test_lock_matches_the_files_and_the_code_passes_the_same_gates_as_generated_code():
    ok, why = verify_lock(ORGAN)
    assert ok, why
    impl, tests = ((ORGAN / n).read_text(encoding="utf-8") for n in ("impl.py", "test_organ.py"))
    assert code_problems(impl, ALLOWED_IMPORTS) == []
    assert signature_problems(impl, ok["contract"]) == []
    assert check_tests(tests, ok["contract"]["rules"]) == []
    assert contract_check(ok["contract"], impl) == []
    report = json.loads((ORGAN / "burn.json").read_text(encoding="utf-8"))
    assert report["passed"] and report["mutation_score"] == ok["lock"]["mutation_score"] >= 0.9


def test_report_find_and_mark_safe_through_the_gateway(app_dir):
    gw = open_app(app_dir)
    try:
        asked = []
        key = "kodoku.local/person.1"
        model = ScriptedModel([
            tool_turn(("find_tools", {"query": "missing person"})),
            tool_turn(("call_tool", {"name": "pfif__create_person",
                                     "arguments": {"full_name": "Ana Ruiz", "home_city": "Cebu"}})),
            tool_turn(("call_tool", {"name": "pfif__add_note", "arguments": {
                "person_record_id": key, "author_name": "Bo", "text": "seen at the school", "status": "believed_alive"}})),
            tool_turn(("call_tool", {"name": "pfif__get_person", "arguments": {"person_record_id": key}})),
            tool_turn(("submit_answer", {"answer": "Ana is believed alive.", "used_tools": ["pfif__get_person"]})),
        ])
        res = ask(gw, model, "Report Ana missing, then record that Bo saw her.", lambda m: asked.append(m) or True)
        assert res.outcome == "answered"
        assert len(asked) == 2  # both writes asked a person; the read did not
        assert "believed_alive" in json.dumps(model.calls[4]["messages"][-1])
        assert [p["full_name"] for p in gw.store.all("Person")] == ["Ana Ruiz"]
    finally:
        gw.close()


def test_a_declined_report_changes_nothing(app_dir):
    gw = open_app(app_dir)
    try:
        model = ScriptedModel([
            tool_turn(("call_tool", {"name": "pfif__create_person", "arguments": {"full_name": "Ana Ruiz"}})),
            tool_turn(("submit_answer", {"answer": "Declined; nothing changed.", "used_tools": []})),
        ])
        assert ask(gw, model, "Report Ana.", lambda m: False).outcome == "answered"
        assert gw.store.all("Person") == []
    finally:
        gw.close()


def test_heartbeat_is_green_then_red_when_the_code_changes(app_dir):
    report = beat(app_dir, scanner=None, scan=False)
    assert report["ok"], report
    impl = app_dir / "raise" / "pfif" / "impl.py"
    impl.write_text(impl.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    assert "impl changed after it passed Burn" in beat(app_dir, None, scan=False)["targets"][0]["problems"][0]
