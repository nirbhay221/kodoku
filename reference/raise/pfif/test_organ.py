"""Spec tests for the PFIF 1.4 reference organ, written from the spec's sentences."""
from datetime import datetime

import pytest
from hypothesis import given, strategies as st

from harness import Rejected, new_organ

names = st.text(st.characters(categories=["L"]), min_size=1, max_size=20)
stamps = st.datetimes(datetime(1900, 1, 1), datetime(2020, 12, 31)).map(lambda d: d.strftime("%Y-%m-%dT%H:%M:%SZ"))
STATUSES = ["information_sought", "is_note_author", "believed_alive", "believed_missing", "believed_dead"]


def person(organ, **fields):
    return organ.call("create_person", **{"full_name": "Ana Ruiz", **fields})["person_record_id"]


def note(organ, key, **fields):
    return organ.call("add_note", **{"person_record_id": key, "author_name": "Bo", "text": "seen", **fields})


@given(names)
def test_pfif_r_001_person_keeps_its_fields(name):
    organ = new_organ()
    key = person(organ, full_name=name, home_city=name, age="20-30", date_of_birth="1990-02")
    got = organ.call("get_person", person_record_id=key)
    assert got["notes"] == [] and got["current"] == {}
    kept = got["person"]
    assert set(kept) == {"person_record_id", "full_name", "home_city", "age", "date_of_birth", "source_date",
                         "entry_date"}
    assert kept["full_name"] == name and kept["home_city"] == name and kept["age"] == "20-30"


@given(st.text(" \t\n", min_size=1, max_size=4))
def test_pfif_r_001_blank_name_refused(blank):
    with pytest.raises(Rejected):
        person(new_organ(), full_name=blank)


@given(st.sampled_from(["male ", "unknown", "F"]))
def test_pfif_r_001_sex_is_one_of_three(sex):
    with pytest.raises(Rejected):
        person(new_organ(), sex=sex)


@given(st.integers(1, 90), st.integers(1, 9))
def test_pfif_r_001_age_range_runs_upward(low, more):
    organ = new_organ()
    assert person(organ, age=str(low)) and person(organ, age=f"{low}-{low}") and person(organ, age=f"{low}-{low + more}")
    with pytest.raises(Rejected):
        person(organ, age=f"{low + more}-{low}")


@given(st.sampled_from(["1990-02-30", "1990-13", "1991-02-29"]))
def test_pfif_r_001_birth_date_is_a_real_date(born):
    organ = new_organ()
    assert person(organ, date_of_birth="1992-02-29") and person(organ, date_of_birth="1990")
    with pytest.raises(Rejected):
        person(organ, date_of_birth=born)


@given(names, names)
def test_pfif_r_002_ids_are_domain_slash_local_and_unique(a, b):
    organ = new_organ()
    one, two = person(organ, full_name=a), person(organ, full_name=b)
    assert one != two
    domain, slash, local = one.partition("/")
    assert domain and domain == domain.lower() and slash and local


@given(names)
def test_pfif_r_002_notes_get_their_own_ids(name):
    organ = new_organ()
    key = person(organ)
    one, two = note(organ, key, text=name)["note_record_id"], note(organ, key)["note_record_id"]
    assert len({key, one, two}) == 3 and "/" in one
    assert organ.call("get_note", note_record_id=one)["note"]["text"] == name


@given(names, names)
def test_pfif_r_003_update_keeps_id_and_restamps(name, city):
    organ = new_organ()
    key = person(organ, full_name=name)
    changed = organ.call("update_person", person_record_id=key, home_city=city)
    got = organ.call("get_person", person_record_id=key)["person"]
    assert changed["person_record_id"] == key == got["person_record_id"]
    assert got["full_name"] == name and got["home_city"] == city
    assert got["source_date"] == changed["source_date"] == changed["entry_date"] == got["entry_date"]


@given(st.text(" \n", min_size=1, max_size=3))
def test_pfif_r_003_update_cannot_blank_the_name_or_be_empty(blank):
    organ = new_organ()
    key = person(organ)
    with pytest.raises(Rejected):
        organ.call("update_person", person_record_id=key, full_name=blank)
    with pytest.raises(Rejected):
        organ.call("update_person", person_record_id=key)


@given(stamps, names)
def test_pfif_r_003_clone_is_not_edited_here(when, name):
    organ = new_organ()
    key = "other.org/7"
    assert organ.call("import_person", person_record_id=key, source_date=when, full_name=name)["kept"] is True
    for tool, extra in (("update_person", {"home_city": "X"}), ("delete_person", {})):
        with pytest.raises(Rejected):
            organ.call(tool, person_record_id=key, **extra)


@given(st.lists(names, min_size=2, max_size=4))
def test_pfif_r_004_entry_dates_never_decrease(all_names):
    organ = new_organ()
    times = [organ.call("create_person", full_name=n)["entry_date"] for n in all_names]
    assert times == sorted(times)


@given(names, stamps)
def test_pfif_r_005_export_from_a_time_includes_that_time(name, before):
    organ = new_organ()
    made = organ.call("create_person", full_name=name)
    key = made["person_record_id"]
    for since in (before, made["entry_date"]):
        assert [p["person_record_id"] for p in organ.call("list_persons", min_entry_date=since)["persons"]] == [key]
    assert organ.call("list_persons", min_entry_date="2999-01-01T00:00:00Z")["persons"] == []
    assert len(organ.call("list_persons")["persons"]) == 1


@given(st.sampled_from(["2020-02-30T00:00:00Z", "2020-01-01T25:00:00Z"]))
def test_pfif_r_005_times_are_real_utc_times(bad):
    organ = new_organ()
    with pytest.raises(Rejected):
        organ.call("list_persons", min_entry_date=bad)
    with pytest.raises(Rejected):
        person(organ, expiry_date=bad)


@given(stamps, stamps, names, names)
def test_pfif_r_006_import_keeps_the_latest_source_date(first, second, one, two):
    organ = new_organ()
    key = "other.org/7"
    assert organ.call("import_person", person_record_id=key, source_date=first, full_name=one)["kept"] is True
    kept = organ.call("import_person", person_record_id=key, source_date=second, full_name=two)["kept"]
    assert kept is (second > first)
    got = organ.call("get_person", person_record_id=key)["person"]
    assert got["full_name"] == (two if kept else one) and got["source_date"] == max(first, second)


@given(stamps, st.sampled_from(["kodoku.local/person.1", "Other.org/7", "other.org/", "/7"]))
def test_pfif_r_006_import_needs_a_foreign_domain_id(when, key):
    with pytest.raises(Rejected):
        new_organ().call("import_person", person_record_id=key, source_date=when, full_name="Ana")


@given(stamps, st.text(" ", min_size=1, max_size=2))
def test_pfif_r_006_imported_live_record_needs_a_name(when, blank):
    organ = new_organ()
    with pytest.raises(Rejected):
        organ.call("import_person", person_record_id="other.org/7", source_date=when)
    with pytest.raises(Rejected):
        organ.call("import_person", person_record_id="other.org/7", source_date=when, full_name=blank)


@given(names, stamps)
def test_pfif_r_007_expired_shows_only_a_placeholder(name, past):
    organ = new_organ()
    key = person(organ, full_name=name, home_city=name, expiry_date=past)
    got = organ.call("get_person", person_record_id=key)
    assert got["notes"] == [] and got["current"] == {}
    assert set(got["person"]) == {"person_record_id", "expiry_date", "source_date", "entry_date"}
    assert got["person"]["expiry_date"] == past
    assert organ.call("search_persons", query=name)["persons"] == []
    assert set(organ.call("list_persons")["persons"][0]) == set(got["person"])
    with pytest.raises(Rejected):
        note(organ, key)


@given(names)
def test_pfif_r_007_future_expiry_changes_nothing_yet(name):
    organ = new_organ()
    key = person(organ, full_name=name, expiry_date="2999-01-01T00:00:00Z")
    assert organ.call("get_person", person_record_id=key)["person"]["full_name"] == name
    assert organ.call("expire_records")["erased"] == 0


@given(stamps, names)
def test_pfif_r_008_due_records_are_erased_once(past, name):
    organ = new_organ()
    key = person(organ, full_name=name, expiry_date=past)
    person(organ)
    assert organ.call("expire_records")["erased"] == 1
    assert organ.call("expire_records")["erased"] == 0
    assert all(name != p.get("full_name") for p in organ.store.find("Person", id=key))


@given(names)
def test_pfif_r_008_erasing_takes_the_notes_too(name):
    organ = new_organ()
    key = person(organ)
    kept = note(organ, key, text=name)["note_record_id"]
    other = note(organ, person(organ))["note_record_id"]
    organ.call("delete_person", person_record_id=key)
    assert [n["id"] for n in organ.store.all("Note")] == [other]
    with pytest.raises(Rejected):
        organ.call("get_note", note_record_id=kept)


@given(stamps)
def test_pfif_r_008_imported_placeholder_spreads_the_deletion(past):
    organ = new_organ()
    key = "other.org/7"
    organ.call("import_person", person_record_id=key, source_date="1800-01-01T00:00:00Z", full_name="Ana")
    note(organ, key)
    assert organ.call("import_person", person_record_id=key, source_date=past, expiry_date=past)["kept"] is True
    assert organ.store.all("Note") == []
    assert "full_name" not in organ.call("get_person", person_record_id=key)["person"]
    assert organ.call("expire_records")["erased"] == 0


@given(names)
def test_pfif_r_009_delete_sets_expiry_to_now_and_restamps(name):
    organ = new_organ()
    key = person(organ, full_name=name)
    done = organ.call("delete_person", person_record_id=key)
    got = organ.call("get_person", person_record_id=key)["person"]
    assert done["person_record_id"] == key
    assert got == {"person_record_id": key, "expiry_date": done["expiry_date"], "source_date": done["expiry_date"],
                   "entry_date": done["expiry_date"]}
    assert organ.call("expire_records")["erased"] == 0
    with pytest.raises(Rejected):
        organ.call("delete_person", person_record_id=key)


@given(names, st.sampled_from(["given_name", "family_name", "alternate_names", "description", "home_city"]))
def test_pfif_r_010_search_covers_identifying_fields(value, field):
    organ = new_organ()
    key = person(organ, full_name="0", **{field: value})
    person(organ, full_name="0", author_name=value)
    found = organ.call("search_persons", query=value)["persons"]
    assert [p["person_record_id"] for p in found] == [key]


@given(st.text(" \n", min_size=1, max_size=3))
def test_pfif_r_010_search_ignores_case_and_wants_every_word(blank):
    organ = new_organ()
    person(organ, full_name="Ana Ruiz")
    assert len(organ.call("search_persons", query=f"{blank}RUIZ ana{blank}")["persons"]) == 1
    assert organ.call("search_persons", query="ana garcia")["persons"] == []
    with pytest.raises(Rejected):
        organ.call("search_persons", query=blank)


@given(names, names)
def test_pfif_r_011_note_keeps_author_and_text(author, text):
    organ = new_organ()
    key = person(organ)
    made = note(organ, key, author_name=author, text=text)
    [kept] = organ.call("get_person", person_record_id=key)["notes"]
    assert kept == organ.call("get_note", note_record_id=made["note_record_id"])["note"]
    assert set(kept) == {"note_record_id", "person_record_id", "author_name", "text", "source_date", "entry_date"}
    assert kept["author_name"] == author and kept["text"] == text and kept["person_record_id"] == key
    assert kept["source_date"] == kept["entry_date"] == made["entry_date"]


@given(st.text(" ", min_size=1, max_size=3))
def test_pfif_r_011_note_needs_author_text_and_a_person(blank):
    organ = new_organ()
    key = person(organ)
    for bad in ({"author_name": blank}, {"text": blank}, {"person_record_id": "other.org/none"}):
        with pytest.raises(Rejected):
            organ.call("add_note", **{"person_record_id": key, "author_name": "Bo", "text": "seen", **bad})


@given(stamps, stamps, st.sampled_from(STATUSES), st.sampled_from(STATUSES))
def test_pfif_r_012_newest_note_gives_the_current_status(when1, when2, status1, status2):
    organ = new_organ()
    key = person(organ)
    note(organ, key, source_date=when1, status=status1, last_known_location="camp")
    note(organ, key, source_date=when2, status=status2)
    got = organ.call("get_person", person_record_id=key)
    assert got["current"] == {"status": status2 if when2 >= when1 else status1, "last_known_location": "camp"}
    assert [n["source_date"] for n in got["notes"]] == sorted([when1, when2])


@given(st.sampled_from(["alive", "believed alive", ""]))
def test_pfif_r_012_status_is_one_of_five(status):
    organ = new_organ()
    key = person(organ)
    with pytest.raises(Rejected):
        note(organ, key, status=status)


@given(names)
def test_pfif_r_013_note_can_link_two_records(name):
    organ = new_organ()
    one, two = person(organ, full_name=name), person(organ, full_name=name)
    made = note(organ, one, linked_person_record_id=two)["note_record_id"]
    assert organ.call("get_note", note_record_id=made)["note"]["linked_person_record_id"] == two
    for bad in (one, "other.org/none"):
        with pytest.raises(Rejected):
            note(organ, one, linked_person_record_id=bad)


@given(st.integers(1, 80))
def test_pfif_r_001_formats_hold_on_update_and_import_too(low):
    organ = new_organ()
    key = person(organ)
    with pytest.raises(Rejected):
        organ.call("update_person", person_record_id=key, age=f"{low + 1}-{low}")
    with pytest.raises(Rejected):
        organ.call("import_person", person_record_id="other.org/7", source_date="2001-01-01T00:00:00Z",
                   full_name="Ana", age=f"{low + 1}-{low}")


@given(names)
def test_pfif_r_007_unknown_record_is_refused(name):
    organ = new_organ()
    with pytest.raises(Rejected):
        organ.call("get_person", person_record_id=f"other.org/{len(name)}")
