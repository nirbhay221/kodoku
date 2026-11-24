"""The standards pack, and the Judge's check that each shared entity names its standard fields."""

from test_judge import DOSSIERS, baseline, good_plan  # noqa: F401 (baseline is a fixture)

from kodoku.judge import check_plan, evidence_pack
from kodoku import standards


def test_pack_has_the_four_standards_with_their_sources():
    pack = standards.load()
    assert sorted(pack) == ["cap-1.2", "edxl-have-2.0", "hxl-1.1", "pfif-1.4"]
    for s in pack.values():
        assert s["source"].startswith("http") and len(s["source_sha256"]) == 64 and s["records"]


def test_pfif_is_the_spec():
    r = standards.load()["pfif-1.4"]["records"]
    assert len(r["person"]) == 25 and len(r["note"]) == 15
    assert {n for n, f in r["person"].items() if f["required"]} == {"person_record_id", "source_date", "full_name"}
    assert r["note"]["status"]["choices"] == ["information_sought", "is_note_author", "believed_alive",
                                              "believed_missing", "believed_dead"]


def test_cap_required_alert_fields_and_choices():
    r = standards.load()["cap-1.2"]["records"]
    assert {n for n, f in r["alert"].items() if f["required"]} == {"identifier", "sender", "sent", "status",
                                                                   "msgType", "scope"}
    assert r["info"]["severity"]["choices"] == ["Extreme", "Severe", "Moderate", "Minor", "Unknown"]


def test_hxl_says_it_is_retired():
    assert standards.load()["hxl-1.1"]["status"] == "retired 2026-01-31"


def errors(baseline, change):
    plan = good_plan()
    change(plan["shared_model"]["entities"][0])
    return check_plan(plan, DOSSIERS, baseline, [])


def test_a_good_mapping_passes(baseline):
    assert errors(baseline, lambda e: None) == []


def test_entity_must_say_which_standard_fields_it_maps_to(baseline):
    errs = errors(baseline, lambda e: e.update(standards=[]))
    assert any("no standard fields" in e for e in errs)


def test_entity_may_say_why_no_standard_applies(baseline):
    assert errors(baseline, lambda e: e.update(standards=[], no_standard_reason="internal queue only")) == []


def test_unknown_standard_field_is_refused(baseline):
    errs = errors(baseline, lambda e: e.update(standards=[{"field": "name", "to": "pfif-1.4:person.nickname"}]))
    assert any("not a field in the standards pack" in e for e in errs)


def test_mapping_from_a_field_the_entity_lacks_is_refused(baseline):
    errs = errors(baseline, lambda e: e.update(standards=[{"field": "ghost", "to": "pfif-1.4:person.full_name"}]))
    assert any("has no field 'ghost'" in e for e in errs)


def test_judge_is_shown_the_fields_it_must_choose_from(baseline):
    shown = evidence_pack(DOSSIERS, baseline)["standards"]
    assert "pfif-1.4:person" in shown and "full_name" in shown["pfif-1.4:person"]
