"""C2 and C3: each planted bug must be caught with no written test and no model."""

import pytest

from kodoku.burn import burn, contract_check
from kodoku.conformance import lifecycles
from kodoku.organ_runtime import Organ, Rejected
from kodoku.isolation import OrganProcess
from kodoku.organ_runtime import Store

S = {"type": "string", "maxLength": 30}
ID = {"type": "object", "properties": {"id": {"type": "string", "maxLength": 80}}, "required": ["id"],
      "additionalProperties": False}


def tool(name, inputs, outputs, read_only=False):
    return {"name": name, "description": name, "read_only": read_only, "needs_confirmation": False,
            "rules": ["T-R-001"], "input_schema": inputs, "output_schema": outputs}


CONTRACT = {"organ": "t", "rules": ["T-R-001"], "tools": [
    tool("create_note", {"type": "object", "properties": {"text": S}, "required": ["text"], "additionalProperties": False},
         {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]}),
    tool("get_note", ID, {"type": "object", "properties": {"id": {"type": "string"}, "text": {"type": "string"}},
                          "required": ["id", "text"]}, True),
    tool("delete_note", ID, {"type": "object"}),
    tool("list_notes", {"type": "object", "properties": {}, "additionalProperties": False},
         {"type": "object", "properties": {"notes": {"type": "array"}}, "required": ["notes"]}, True),
]}

GOOD = '''def create_note(store, *, text):
    if text == "no":
        raise ValueError("refused")
    return {"id": store.put("Note", {"text": text})}


def get_note(store, *, id):
    note = store.get("Note", id)
    if note is None:
        raise ValueError("no such note")
    return {"id": id, "text": note["text"]}


def delete_note(store, *, id):
    if not store.delete("Note", id):
        raise ValueError("no such note")
    return {}


def list_notes(store):
    return {"notes": store.all("Note")}
'''

BUGS = {
    "crash": ('    if text == "no":', '    if not text:\n        return {"id": 1 / 0}\n    if text == "no":'),
    "wrong output": ('return {"id": store.put("Note", {"text": text})}',
                     'store.put("Note", {"text": text})\n    return {"id": 7}'),
    "refusal changes records": ('    note = store.get("Note", id)\n    if note is None:\n',
                                '    note = store.get("Note", id)\n    if note is None:\n        store.put("Log", {"id": id})\n'),
    "read-only tool writes": ('    return {"notes": store.all("Note")}',
                              '    store.put("Log", {"seen": True})\n    return {"notes": store.all("Note")}'),
    "cannot read back": ('    note = store.get("Note", id)', '    note = store.get("Notes", id)'),
    "not in the list": ('return {"notes": store.all("Note")}', 'return {"notes": []}'),
    "delete keeps it": ('    if not store.delete("Note", id):', '    if store.get("Note", id) is None:'),
}


def test_a_correct_organ_passes():
    assert contract_check(CONTRACT, GOOD) == []


@pytest.mark.parametrize("bug", sorted(BUGS))
def test_planted_bug_is_caught(bug):
    old, new = BUGS[bug]
    assert GOOD.count(old) == 1
    assert contract_check(CONTRACT, GOOD.replace(old, new))


def test_lifecycle_is_found_and_absence_is_reported():
    found, unchecked = lifecycles(CONTRACT)
    assert found[0] == {"create": "create_note", "read": "get_note", "list": "list_notes", "delete": "delete_note"}
    assert unchecked == []
    odd = {**CONTRACT, "tools": [tool("merge_people", ID, {"type": "object"})]}
    assert lifecycles(odd) == ([], ["merge_people"])


def test_burn_fails_an_organ_that_breaks_its_contract_though_its_tests_pass():
    tests = '''from hypothesis import given, strategies as st
from harness import new_organ


@given(st.text("abc", min_size=1, max_size=5))
def test_t_r_001_kept(text):
    organ = new_organ()
    note = organ.call("create_note", text=text)["id"]
    assert organ.call("get_note", id=note)["text"] == text
'''
    old, new = BUGS["read-only tool writes"]
    report = burn(CONTRACT, GOOD.replace(old, new), tests, ["T-R-001"], mutant_limit=3, threshold=0.0)
    assert report.tests_pass and report.contract_problems and not report.passed


def test_lone_surrogate_is_refused_and_does_not_kill_the_worker(tmp_path):
    """JSON allows "\\ud800"; UTF-8 does not."""
    impl = tmp_path / "impl.py"
    impl.write_text(GOOD, encoding="utf-8")
    store = Store()
    worker = OrganProcess(impl, store)
    organ = Organ(CONTRACT, worker, store)
    try:
        with pytest.raises(Rejected, match="Unicode"):
            organ.call("create_note", text="\ud800")
    finally:
        worker.close()


@pytest.mark.parametrize("schema", [
    {"type": "string", "pattern": "^[a-z]{2}/[0-9]+$"},
    {"type": "integer", "minimum": 0, "exclusiveMaximum": 5},
    {"type": "number", "multipleOf": 0.5},
    {"type": ["string", "null"], "maxLength": 4},
    {"type": "array", "items": {"enum": ["a", "b"]}, "minItems": 1, "maxItems": 2, "uniqueItems": True},
    {"anyOf": [{"const": 7}, {"type": "boolean"}]},
    {"type": "object", "additionalProperties": {"type": "integer"}, "minProperties": 1},
])
def test_generated_inputs_fit_their_schema(schema):
    from hypothesis import given, settings
    import jsonschema
    from kodoku.schema_inputs import inputs

    seen = []

    @settings(max_examples=30, database=None, deadline=None)
    @given(inputs(schema))
    def run(value):
        jsonschema.Draft202012Validator(schema).validate(value)
        seen.append(value)

    run()
    assert seen


def test_schema_that_cannot_be_fuzzed_is_named():
    from kodoku.schema_inputs import problems
    assert "allOf" in problems({"type": "object", "properties": {"a": {"allOf": [{}]}}})[0]
