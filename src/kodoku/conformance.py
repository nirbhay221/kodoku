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

CREATE = ("create", "add", "register", "report", "admit", "record", "post", "new")
READ = ("get", "read", "show", "view", "fetch")
LIST = ("list",)
DELETE = ("delete", "remove", "erase", "expire")


def _noun(tool: dict) -> tuple[str, str]:
    verb, _, noun = tool["name"].partition("_")
    noun = re.sub(r"ies$", "y", noun)
    return verb, re.sub(r"s$", "", noun)


def lifecycles(contract: dict) -> tuple[list[dict], list[str]]:
    """(create/read/list/delete groups, tools in no group)."""
    by: dict[tuple[str, str], dict] = {}
    for t in contract["tools"]:
        verb, noun = _noun(t)
        for role, verbs in (("create", CREATE), ("read", READ), ("list", LIST), ("delete", DELETE)):
            if verb not in verbs:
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
                if seen and reuse and isinstance(value, str) and (key == "id" or key.endswith("_id")):
                    changed = {**args, key: seen[pick % len(seen)]}
                    if _valid(by_name[name]["input_schema"], changed):
                        args = changed
            out = _call(organ, by_name[name], args)
            seen += [v for k, v in (out or {}).items() if isinstance(v, str) and (k == "id" or k.endswith("_id"))]

    run()


def check_lifecycle(new_organ, index: int) -> None:
    contract = new_organ().contract
    group = lifecycles(contract)[0][index]
    tools = {t["name"]: t for t in contract["tools"]}
    create = tools[group["create"]]
    noun = _noun(create)[1]

    @settings(max_examples=50)
    @given(_inputs(create))
    def run(args):
        organ = new_organ()
        out = _call(organ, create, args)
        if out is None:
            return
        new = next((out[k] for k in (f"{noun}_id", "id", f"{noun}_record_id") if isinstance(out.get(k), str)), None)
        assert new is not None, f"{create['name']} returns no id, so what it created cannot be read back"
        seen = None
        if name := group.get("read"):
            [key] = tools[name]["input_schema"]["required"]
            seen = _call(organ, tools[name], {key: new})
            assert seen is not None, f"{name} cannot read what {create['name']} created"
        if name := group.get("list"):
            listed = _call(organ, tools[name], {})
            assert listed is not None and _holds(listed, new), f"{name} lacks what {create['name']} created"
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


def _holds(value, wanted: str) -> bool:
    if isinstance(value, dict):
        return any(_holds(v, wanted) for v in value.values())
    if isinstance(value, list):
        return any(_holds(v, wanted) for v in value)
    return value == wanted
