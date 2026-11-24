"""Hypothesis inputs from a tool's JSON Schema, on Hypothesis's public API only.

hypothesis-jsonschema (last release 2024-02) was tried first. It calls private Hypothesis internals that
the current Hypothesis no longer has, and fails on every object schema. This covers the keywords a tool
contract needs. `problems` names any other, so a contract is refused instead of left untested.
"""

from __future__ import annotations

import math

import jsonschema
from hypothesis import strategies as st

KEYWORDS = {"type", "properties", "required", "additionalProperties", "items", "minItems", "maxItems",
            "uniqueItems", "minLength", "maxLength", "pattern", "minimum", "maximum", "exclusiveMinimum",
            "exclusiveMaximum", "multipleOf", "enum", "const", "anyOf", "oneOf", "minProperties", "maxProperties",
            # annotations
            "title", "description", "default", "examples", "format", "$schema", "$comment"}
SPARE = st.one_of(st.none(), st.booleans(), st.integers(-99, 99), st.text(st.characters(codec="utf-8"), max_size=8))


def problems(schema, where: str = "schema") -> list[str]:
    if not isinstance(schema, dict):
        return []
    out = [f"{where}: keyword {k} cannot be fuzzed; say it with {', '.join(('type', 'enum', 'pattern', 'anyOf'))}"
           for k in sorted(set(schema) - KEYWORDS)]
    for name, sub in (schema.get("properties") or {}).items():
        out += problems(sub, f"{where}.{name}")
    for key in ("items", "additionalProperties"):
        out += problems(schema.get(key), f"{where}.{key}")
    for key in ("anyOf", "oneOf"):
        for i, sub in enumerate(schema.get(key) or []):
            out += problems(sub, f"{where}.{key}[{i}]")
    return out


def inputs(schema) -> st.SearchStrategy:
    """Values the schema allows. Each one is checked by the real validator before it is used."""
    if bad := problems(schema):
        raise ValueError(bad[0])
    return _build(schema).filter(jsonschema.Draft202012Validator(schema).is_valid)


def _build(s) -> st.SearchStrategy:
    if s is False:
        return st.nothing()
    if s is True or not s:
        return SPARE
    if "const" in s:
        return st.just(s["const"])
    if "enum" in s:
        return st.sampled_from(s["enum"])
    for key in ("anyOf", "oneOf"):
        if key in s:
            rest = {k: v for k, v in s.items() if k != key}
            return st.one_of([_build({**rest, **sub}) if isinstance(sub, dict) else _build(sub) for sub in s[key]])
    kind = s.get("type") or ("object" if "properties" in s else None)
    if isinstance(kind, list):
        return st.one_of([_build({**s, "type": k}) for k in kind])
    if kind == "null":
        return st.none()
    if kind == "boolean":
        return st.booleans()
    if kind == "string" or (kind is None and {"minLength", "maxLength", "pattern"} & set(s)):
        low = s.get("minLength", 0)
        high = s.get("maxLength", low + 40)
        chars = st.characters(codec="utf-8")
        if "pattern" in s:
            return st.from_regex(s["pattern"], alphabet=chars).filter(lambda v: low <= len(v) <= high)
        short = st.text(chars, min_size=low, max_size=min(high, low + 40))
        # one value sits on the upper bound, where length mistakes live
        return st.one_of(short, st.just("x" * high)) if "maxLength" in s and high <= 10_000 else short
    if kind == "integer":
        low, high = s.get("minimum"), s.get("maximum")
        if "exclusiveMinimum" in s:
            low = math.floor(s["exclusiveMinimum"]) + 1
        if "exclusiveMaximum" in s:
            high = math.ceil(s["exclusiveMaximum"]) - 1
        low, high = (None if low is None else math.ceil(low)), (None if high is None else math.floor(high))
        if step := s.get("multipleOf"):
            return st.integers(-1000, 1000).map(lambda n: int(n * step))
        return st.integers(low, high)
    if kind == "number":
        low, high = s.get("minimum", s.get("exclusiveMinimum")), s.get("maximum", s.get("exclusiveMaximum"))
        if step := s.get("multipleOf"):
            return st.integers(-1000, 1000).map(lambda n: n * step)
        return st.floats(low, high, allow_nan=False, allow_infinity=False)
    if kind == "array":
        low = s.get("minItems", 0)
        high = min(s.get("maxItems", low + 5), low + 5)
        unique = repr if s.get("uniqueItems") else None
        return st.lists(_build(s.get("items", True)), min_size=low, max_size=high, unique_by=unique)
    if kind == "object":
        props, need = s.get("properties") or {}, set(s.get("required", []))
        fixed = st.fixed_dictionaries({k: _build(props.get(k, True)) for k in sorted(need)},
                                      optional={k: _build(v) for k, v in props.items() if k not in need})
        extra = s.get("additionalProperties", True)
        if not props and extra is not False:  # a free-form map
            low = s.get("minProperties", 0)
            more = st.dictionaries(st.text("abcxyz_", min_size=1, max_size=8), _build(extra), min_size=low,
                                   max_size=min(s.get("maxProperties", low + 4), low + 4))
            return st.builds(lambda a, b: {**b, **a}, fixed, more)
        return fixed
    return SPARE
