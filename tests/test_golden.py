"""Golden master core: paths, noise from two recordings, comparison. Values worked out by hand."""

from kodoku import golden as G


def test_flatten_keeps_empty_containers_and_paths():
    assert G.flatten({"a": {"b": [1, {"c": None}], "d": []}, "e": {}}) == {
        "a.b[0]": 1, "a.b[1].c": None, "a.d": [], "e": {}}
    assert G.flatten(5) == {"": 5}


def test_noise_finds_changing_fields_and_reordered_lists():
    a = {"time": "12:00", "id": 7, "rows": [{"x": 1}, {"x": 2}], "tags": ["p", "q"]}
    b = {"time": "12:01", "id": 7, "rows": [{"x": 2}, {"x": 1}], "tags": ["p", "q"], "extra": True}
    n = G.noise(a, b)
    assert n == {"fields": ["extra", "time"], "unordered": ["rows"]}


def test_compare_ignores_noise_but_not_behaviour():
    old = {"time": "12:00", "count": "3", "rows": [{"x": 1}, {"x": 2}], "limit_ignored": [1, 2, 3]}
    ignored = {"fields": ["time"], "unordered": ["rows"]}
    same = {"time": "09:30", "count": "3", "rows": [{"x": 2}, {"x": 1}], "limit_ignored": [1, 2, 3]}
    assert G.compare(old, same, ignored) == []
    new = {"time": "x", "count": 3, "rows": [{"x": 2}, {"x": 9}], "limit_ignored": [1, 2], "more": 1}
    got = {(d["path"], d["kind"]) for d in G.compare(old, new, ignored)}
    assert got == {("rows", "list content differs"),
                   ("count", "value differs"),                 # "3" and 3 are different to a client
                   ("limit_ignored[2]", "missing from the new answer"),
                   ("more", "only in the new answer")}


def test_compare_counts_empty_versus_filled():
    assert [d["kind"] for d in G.compare({"a": []}, {"a": [1]})] == ["missing from the new answer",
                                                                       "only in the new answer"]


def test_parse_reads_json_and_keeps_other_bodies():
    assert G.parse({"status": 200, "type": "application/json; charset=utf-8", "body": '{"a": 1}'}) == {
        "status": 200, "type": "application/json", "body": {"a": 1}}
    assert G.parse({"status": 404, "type": "text/html", "body": "<h1>no</h1>"})["body"] == "<h1>no</h1>"


def test_golden_file_and_check():
    cases = [{"name": "one", "request": {"path": "/a"}}, {"name": "two", "request": {"path": "/b"}}]
    r1 = [{"status": 200, "type": "application/json", "body": '{"v": 1, "t": 5}'},
          {"status": 200, "type": "application/json", "body": '{"v": 2}'}]
    r2 = [{"status": 200, "type": "application/json", "body": '{"v": 1, "t": 6}'},
          {"status": 200, "type": "application/json", "body": '{"v": 2}'}]
    g = G.make_golden(cases, r1, r2)
    assert g["cases"][0]["noise"]["fields"] == ["body.t"] and g["cases"][1]["noise"]["fields"] == []
    rep = G.check(g, {"one": {"status": 200, "type": "application/json", "body": {"v": 1, "t": 99}},
                      "two": {"status": 200, "type": "application/json", "body": {"v": 3}}})
    assert rep["matched"] == ["one"] and rep["not_answered"] == []
    assert rep["differs"] == [{"name": "two", "diffs": [
        {"path": "body.v", "kind": "value differs", "expected": 2, "actual": 3}]}]
    assert G.check(g, {})["not_answered"] == ["one", "two"]


def test_real_ushahidi_golden_catches_a_rewrite_that_changes_behaviour():
    """golden/ushahidi-v2/golden.json was recorded from the real app (two fresh copies; a third matched
    33 of 33). A rewrite that 'fixes' a quirk is still a change, and is reported where it happens."""
    import copy
    import json
    from pathlib import Path
    gold = json.loads((Path(__file__).parents[1] / "golden" / "ushahidi-v2" / "golden.json").read_text("utf-8"))
    answers = {c["name"]: copy.deepcopy(c["answer"]) for c in gold["cases"]}
    assert G.check(gold, answers)["matched"] == [c["name"] for c in gold["cases"]]  # the old app vs itself

    answers["countries limit 2"]["body"]["payload"]["countries"] = \
        answers["countries limit 2"]["body"]["payload"]["countries"][:2]   # honours limit, unlike the old app
    answers["category missing id"]["body"]["error"]["code"] = 7          # "007" as a number
    answers["map center"]["status"] = 200                                # no longer crashes
    rep = G.check(gold, answers)
    by = {d["name"]: d["diffs"] for d in rep["differs"]}
    assert set(by) == {"countries limit 2", "category missing id", "map center"}
    assert all(d["kind"] == "missing from the new answer" and d["path"].startswith("body.payload.countries[")
               for d in by["countries limit 2"]) and len(by["countries limit 2"]) > 200
    assert by["category missing id"] == [{"path": "body.error.code", "kind": "value differs",
                                          "expected": "007", "actual": 7}]
    assert by["map center"] == [{"path": "status", "kind": "value differs", "expected": 500, "actual": 200}]


def test_reordered_objects_with_keys_in_another_order_are_order_noise():
    a = {"rows": [{"x": 1, "y": 2}, {"x": 3, "y": 4}]}
    b = {"rows": [{"y": 4, "x": 3}, {"y": 2, "x": 1}]}  # same rows, other order, keys written differently
    assert G.noise(a, b) == {"fields": [], "unordered": ["rows"]}
    assert G.compare(a, b, {"fields": [], "unordered": ["rows"]}) == []


def test_make_golden_needs_one_answer_per_case_in_each_recording():
    import pytest
    one = [{"status": 200, "type": "", "body": "x"}]
    with pytest.raises(ValueError, match="one answer per case"):
        G.make_golden([{"name": "a", "request": {}}], one, [])
