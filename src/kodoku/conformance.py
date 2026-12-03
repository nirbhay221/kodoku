"""Contract fuzzing (C2) and generic stateful checks (C3). No model and no written test.

Burn runs these inside its own sandboxed pytest run, against the worker the gateway would use:
- every tool, on inputs generated from its schema (schema_inputs.py): no crash, results match the
  output schema, a refused call changes nothing, a read-only tool changes nothing;
- inputs that break the schema are refused;
- random sequences of all tools on one store keep those same promises;
- create, read, list, delete: what was created can be read back, what was deleted is gone.

The last one finds tools by name (create_x, get_x, list_xs, delete_x). Tools it could not pair are
reported as unchecked, never counted as checked.
"""

from __future__ import annotations

import json
import re

import jsonschema
from hypothesis import HealthCheck, given, settings as _settings, strategies as st

from .organ_runtime import Rejected
from .schema_inputs import inputs

CREATE = ("create", "add", "register", "report", "admit", "record", "post", "new", "submit", "receive", "save",
          "store", "insert", "upload", "import", "ingest", "log", "enqueue", "queue", "send", "open", "file")
READ = ("get", "read", "show", "view", "fetch", "lookup", "find")
LIST = ("list",)
DELETE = ("delete", "remove", "erase", "expire")


def _new_id(tool: dict) -> str | None:
    """The id field a write tool hands back without taking it in: the mark of a tool that makes something,
    whatever its verb (configure_layer returned layer_id; update_layer_opacity takes and returns it)."""
    if tool["read_only"]:
        return None
    given = set((tool["input_schema"].get("properties") or {}))
    out = (tool["output_schema"].get("properties") or {})
    return next((k for k in out if (k == "id" or k.endswith("_id")) and k not in given), None)


def creates(tool: dict) -> bool:
    return not tool["read_only"] and (_noun(tool)[0] in CREATE or _new_id(tool) is not None)


def _noun(tool: dict) -> tuple[str, str]:
    verb, _, noun = tool["name"].partition("_")
    noun = re.sub(r"ies$", "y", noun)
    return verb, re.sub(r"s$", "", noun)


def _fields(schema, depth: int = 0) -> set[str]:
    """Every property name in a JSON schema, nested objects and arrays included."""
    if not isinstance(schema, dict) or depth > 6:
        return set()
    out: set[str] = set()
    for k, v in (schema.get("properties") or {}).items():
        out |= {k} | _fields(v, depth + 1)
    for key in ("items", "additionalProperties"):
        out |= _fields(schema.get(key), depth + 1)
    return out


def _open(schema: dict) -> bool:
    """Whether a read tool's records are of undeclared shape: one of its outputs is a list with no declared
    fields, or an object with none. A free-form value inside a declared record (a report's answers) is not."""
    for v in (schema.get("properties") or {}).values():
        if not isinstance(v, dict):
            continue
        rec = v.get("items") if v.get("type") == "array" else v if v.get("type") == "object" else None
        if v.get("type") == "array" and not isinstance(rec, dict):
            return True
        if isinstance(rec, dict) and rec.get("type") in (None, "object") and not rec.get("properties")                 and rec.get("additionalProperties") is not False:
            return True
    return False


def unseen_creates(contract: dict) -> list[str]:
    """Write tools whose stored values nothing shows. A write tool that makes something (creates), or that takes
    three or more values (configure_layer took 26 and returned only layer_id), must have at least half of its
    values come back: from a read-only tool's output (admit_patient's name and ward from find_person), or from its
    own reply. Otherwise nothing it stores can be checked: on a real raise every mutant on a stored field survived
    however the tests were written."""
    reads = [t for t in contract["tools"] if t["read_only"]]
    if any(_open(t["output_schema"]) for t in reads):
        return []  # a read tool returns records of undeclared shape: it may show anything, so nothing is refused
    shows = [_fields(t["output_schema"]) for t in reads]
    out = []
    for t in contract["tools"]:
        if t["read_only"]:
            continue
        given = {f for f in _fields(t["input_schema"]) if f not in ("record", "records", "id") and not f.endswith("_id")}
        if not given or not (creates(t) or len(given) >= 3):
            continue
        if not any(len(given & s) * 2 >= len(given) for s in shows + [_fields(t["output_schema"])]):
            out.append(t["name"])
    return out


def lifecycles(contract: dict) -> tuple[list[dict], list[str]]:
    """(create/read/list/delete groups, tools in no group)."""
    by: dict[tuple[str, str], dict] = {}
    for t in contract["tools"]:
        verb, noun = _noun(t)
        made = _new_id(t)
        if made and verb not in CREATE and made != "id":  # named by what it makes: layer_id -> layer
            noun = re.sub(r"s$", "", re.sub(r"ies$", "y", made[:-3]))
        for role, verbs in (("create", CREATE), ("read", READ), ("list", LIST), ("delete", DELETE)):
            if verb not in verbs and not (role == "create" and creates(t)):
                continue
            needed = len(t["input_schema"].get("required", []))
            fits = {"create": not t["read_only"], "read": t["read_only"] and needed == 1,
                    "list": t["read_only"] and needed == 0, "delete": not t["read_only"] and needed == 1}[role]
            if fits:
                by.setdefault((noun, role), t)
    groups = []
    for (noun, role), t in by.items():
        if role != "create":
            continue
        group = {r: by[noun, r]["name"] for r in ("read", "list", "delete") if (noun, r) in by}
        if "read" in group or "list" in group:
            groups.append({"create": t["name"], **group})
    used = {name for g in groups for name in g.values()}
    return groups, [t["name"] for t in contract["tools"] if t["name"] not in used]


def _id_types(schema) -> set[str]:
    t = (schema or {}).get("type")
    return set(t) if isinstance(t, list) else {t} if t else {"string", "integer"}


def id_places(create: dict) -> list[tuple[str | None, str, dict]]:
    """Where a create tool's reply holds the id of what it made, best first, as (list field or None, key, schema).
    A tool that makes many at once (import_categories) returns them as records; their ids come before a top-level
    id, which there names the batch: on a real raise a batch id was read as a category's and could never be found."""
    noun = _noun(create)[1]
    props = create["output_schema"].get("properties") or {}
    out = []
    if f"{noun}_id" in props:
        out.append((None, f"{noun}_id", props[f"{noun}_id"]))
    for field, v in props.items():
        items = v.get("items") if isinstance(v, dict) and v.get("type") == "array" else None
        inner = (items or {}).get("properties") or {} if isinstance(items, dict) else {}
        for k in (f"{noun}_id", "id"):
            if k in inner:
                out.append((field, k, inner[k]))
                break
    for k in ("id", f"{noun}_record_id", _new_id(create)):
        if k and k in props and (None, k, props[k]) not in out:
            out.append((None, k, props[k]))
    return out


def made_id(out: dict, places: list) -> object:
    """The first id a create tool's reply holds, by id_places."""
    for field, key, _ in places:
        v = out.get(key) if field is None else next((r.get(key) for r in (out.get(field) or [])
                                                      if isinstance(r, dict) and _is_id(r.get(key))), None)
        if _is_id(v):
            return v
    return None


def lifecycle_problems(contract: dict) -> list[str]:
    """What check_lifecycle would demand that the contract itself makes impossible, found before any test or code is
    written: on a real raise the implementer met it only at the end, could change no schema, and gave up."""
    tools = {t["name"]: t for t in contract["tools"]}
    errs = []
    for g in lifecycles(contract)[0]:
        create = tools[g["create"]]
        noun = _noun(create)[1]
        places = id_places(create)
        if not places:
            errs.append(f"tool {create['name']} makes {noun} records that {', '.join(v for k, v in g.items() if k != 'create')}"
                        f" can show, but returns no id ({noun}_id or id, or a list of the records it made, each with "
                        "its id) to find them by: add it to its output_schema")
            continue
        out_types = _id_types(places[0][2]) & {"string", "integer"}
        shown = places[0][1] if places[0][0] is None else f"{places[0][0]}[].{places[0][1]}"
        for role in ("read", "delete"):
            if role not in g:
                continue
            ins = tools[g[role]]["input_schema"]
            [key] = ins["required"]
            if not (_id_types((ins.get("properties") or {}).get(key)) & out_types):
                errs.append(f"tool {g[role]} takes {key} as {sorted(_id_types(ins['properties'][key]))}, but "
                            f"{create['name']} returns {shown} as {sorted(out_types)}: make them the same type")
    return errs


def test_source(contract: dict) -> str:
    """The fixed test module Burn runs, one function per promise so each failure has its own name."""
    lines = ["from harness import new_organ", "from kodoku import conformance as c", ""]
    for i in range(len(contract["tools"])):
        lines += [f"def test_contract_tool_{i}():", f"    c.check_tool(new_organ, {i})", ""]
    lines += ["def test_contract_sequences():", "    c.check_sequences(new_organ)", ""]
    for i in range(len(lifecycles(contract)[0])):
        lines += [f"def test_contract_lifecycle_{i}():", f"    c.check_lifecycle(new_organ, {i})", ""]
    return "\n".join(lines)


def settings(max_examples: int):
    return _settings(max_examples=max_examples, derandomize=True, database=None, deadline=None,
                     suppress_health_check=[HealthCheck.too_slow, HealthCheck.filter_too_much,
                                            HealthCheck.data_too_large, HealthCheck.large_base_example])


def _inputs(tool: dict):
    return inputs(tool["input_schema"])


def _valid(schema: dict, value) -> bool:
    return jsonschema.Draft202012Validator(schema).is_valid(value)


def _records(organ) -> list:
    return organ.store.snapshot()


def _call(organ, tool: dict, args: dict) -> dict | None:
    """One call with the promises every call must keep. None when the organ refused it."""
    before = _records(organ)
    try:
        out = organ.call(tool["name"], **args)
    except Rejected:
        assert _records(organ) == before, f"{tool['name']} refused the call but changed records"
        return None
    except Exception as e:
        raise AssertionError(f"{tool['name']} broke on input its schema allows: {e}") from e
    if tool["read_only"]:
        assert _records(organ) == before, f"{tool['name']} says read_only but changed records"
    return out


def _broken(schema: dict, good: dict):
    """Inputs one change away from `good` that the schema forbids."""
    cases = [{**good, "kodoku_unknown_key": 1}]
    cases += [{k: v for k, v in good.items() if k != r} for r in schema.get("required", [])]
    for name in schema.get("properties", {}):
        cases += [{**good, name: bad} for bad in (None, 1.5, True, [], {}, "", "x" * 5000)]
    return [c for c in cases if not _valid(schema, c)]


def check_tool(new_organ, index: int) -> None:
    tool = new_organ().contract["tools"][index]

    @settings(max_examples=60)
    @given(_inputs(tool))
    def accepts(args):
        _call(new_organ(), tool, args)

    @settings(max_examples=8)
    @given(_inputs(tool))
    def refuses(args):
        organ = new_organ()
        for bad in _broken(tool["input_schema"], args):
            try:
                organ.call(tool["name"], **bad)
            except Rejected:
                continue
            raise AssertionError(f"{tool['name']} accepted input that breaks its schema: {json.dumps(bad)[:300]}")

    accepts()
    refuses()


def check_sequences(new_organ) -> None:
    tools = new_organ().contract["tools"]
    step = st.one_of([st.tuples(st.just(t["name"]), _inputs(t), st.integers(0, 50), st.booleans()) for t in tools])
    by_name = {t["name"]: t for t in tools}

    @settings(max_examples=50)
    @given(st.lists(step, min_size=2, max_size=10))
    def run(steps):
        organ, seen = new_organ(), []
        for name, args, pick, reuse in steps:
            args = dict(args)
            for key, value in list(args.items()):
                if seen and reuse and _is_id(value) and (key == "id" or key.endswith("_id")):
                    changed = {**args, key: seen[pick % len(seen)]}
                    if _valid(by_name[name]["input_schema"], changed):
                        args = changed
            out = _call(organ, by_name[name], args)
            seen += [v for k, v in (out or {}).items() if _is_id(v) and (k == "id" or k.endswith("_id"))]

    run()


def check_lifecycle(new_organ, index: int) -> None:
    contract = new_organ().contract
    group = lifecycles(contract)[0][index]
    tools = {t["name"]: t for t in contract["tools"]}
    create = tools[group["create"]]
    places = id_places(create)

    @settings(max_examples=50)
    @given(_inputs(create))
    def run(args):
        organ = new_organ()
        out = _call(organ, create, args)
        if out is None:
            return
        new = made_id(out, places)
        assert new is not None, f"{create['name']} returns no id, so what it created cannot be read back"
        given = set((create["input_schema"].get("properties") or {}))
        key = next((k for f, k, _ in places if f is None and k in given and args.get(k) == new), None)
        if key and group.get("list"):  # the caller chose the id: the same one twice must not make two records
            twice = new_organ()
            _call(twice, create, args)
            _call(twice, create, args)
            n = _count(_call(twice, tools[group["list"]], {}) or {}, key, new)
            assert n <= 1, (f"{create['name']} called twice with the same {key} {str(new)[:40]!r} made {n} "
                            "records; refuse the second call or replace the first record")
        seen = None
        if name := group.get("read"):
            [key] = tools[name]["input_schema"]["required"]
            seen = _call(organ, tools[name], {key: new})
            assert seen is not None, f"{name} cannot read what {create['name']} created ({key}={new!r})"
        if name := group.get("list"):
            listed = _call(organ, tools[name], {})
            assert listed is not None and _holds(listed, new), (
                f"{name} lacks what {create['name']} created: it returned the id {new!r}, and {name} "
                + ("refused the call" if listed is None else f"lists the ids {_ids(listed)[:6]!r}"))
        if name := group.get("delete"):
            [key] = tools[name]["input_schema"]["required"]
            if _call(organ, tools[name], {key: new}) is None:
                return  # a rule may forbid deleting; the refusal changed nothing
            if reader := group.get("read"):
                [key] = tools[reader]["input_schema"]["required"]
                after = _call(organ, tools[reader], {key: new})
                # a placeholder may stay (PFIF 3.3), the same record may not
                assert after is None or after != seen, f"{reader} still returns what {name} deleted"
            elif lister := group.get("list"):
                assert not _holds(_call(organ, tools[lister], {}) or {}, new), f"{lister} still has what {name} deleted"

    run()


def _count(value, key: str, wanted) -> int:
    """How many records in a reply have key == wanted."""
    if isinstance(value, list):
        return sum(_count(v, key, wanted) for v in value)
    if not isinstance(value, dict):
        return 0
    return int(value.get(key) == wanted) + sum(_count(v, key, wanted) for v in value.values()
                                               if isinstance(v, (list, dict)))


def _ids(value) -> list:
    """The id-like values in a reply, for a message: the values of id and *_id keys, in order."""
    if isinstance(value, list):
        return [x for v in value for x in _ids(v)]
    if not isinstance(value, dict):
        return []
    return [v for k, v in value.items() if (k == "id" or k.endswith("_id")) and _is_id(v)] +         [x for v in value.values() if isinstance(v, (list, dict)) for x in _ids(v)]


def _is_id(value) -> bool:
    """An id is text or a whole number: the old systems' bigint keys stay numbers in the new app."""
    return isinstance(value, str) or (isinstance(value, int) and not isinstance(value, bool))


def _holds(value, wanted) -> bool:
    if isinstance(value, dict):
        return any(_holds(v, wanted) for v in value.values())
    if isinstance(value, list):
        return any(_holds(v, wanted) for v in value)
    return value == wanted
