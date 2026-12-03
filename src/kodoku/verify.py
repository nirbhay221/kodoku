"""Check every claim an assessor makes before it reaches a dossier.

A claim survives only if each of its sources names a real file at the pinned commit, a line range
inside that file, and a short quote that really appears in those lines. The quote proves the
agent read the lines it cites (AgenTest asks for a supporting quotation for the same reason).
Rules must also be written in EARS form. Every field of an entity claim must be a field the parser found
for that entity, or be written in the lines the claim cites.

Evidence and confidence are never taken from the model. They come from the kind of file cited:
code and a test together give `high`, code alone `medium`, docs or config alone `low`. So
confidence cannot be inflated.

Accepted items get stable IDs: `<ORGAN>-<letter>-<nnn>`, where the letter is R rules, E entities,
W workflows, I interfaces, S code security, O obsolete, Q open questions.
"""

from __future__ import annotations

import re

from .organ_tools import OrganView, file_kind

MAX_CITED_LINES = 300
MIN_QUOTE_CHARS = 6

SOURCE = {
    "type": "object", "additionalProperties": False, "required": ["file", "lines", "quote"],
    "properties": {
        "file": {"type": "string", "minLength": 1, "maxLength": 500},
        "lines": {"type": "array", "prefixItems": [{"type": "integer"}, {"type": "integer"}],
                  "items": False, "minItems": 2},
        "quote": {"type": "string", "minLength": 1, "maxLength": 400,
                  "description": "a short exact snippet copied from inside the cited lines"},
    },
}
SOURCES = {"type": "array", "minItems": 1, "maxItems": 8, "items": SOURCE}
SHORT = {"type": "string", "minLength": 1, "maxLength": 300}
LONG = {"type": "string", "minLength": 1, "maxLength": 2000}


def _obj(required: list[str], props: dict) -> dict:
    return {"type": "object", "additionalProperties": False, "required": required, "properties": props}


KINDS = {
    "rules": ("R", _obj(["ears", "sources"], {"ears": LONG, "sources": SOURCES})),
    "entities": ("E", _obj(["name", "fields", "sources"], {
        "name": SHORT,
        "fields": {"type": "array", "maxItems": 200, "items": _obj(["name", "type"], {
            "name": SHORT, "type": SHORT, "constraints": SHORT})},
        "relations": {"type": "array", "maxItems": 50, "items": SHORT},
        "sources": SOURCES})),
    "workflows": ("W", _obj(["name", "trigger", "steps", "outcome", "sources"], {
        "name": SHORT, "trigger": SHORT,
        "steps": {"type": "array", "minItems": 1, "maxItems": 40, "items": SHORT},
        "outcome": SHORT, "sources": SOURCES})),
    "interfaces": ("I", _obj(["kind", "detail", "sources"], {
        "kind": {"enum": ["http", "sms", "email", "feed", "api", "queue", "file", "other"]},
        "detail": LONG, "sources": SOURCES})),
    "code_security": ("S", _obj(["problem", "severity", "sources"], {
        "problem": LONG, "severity": {"enum": ["critical", "high", "medium", "low"]}, "sources": SOURCES})),
    "obsolete": ("O", _obj(["what", "why", "sources"], {"what": SHORT, "why": LONG, "sources": SOURCES})),
    "open_questions": ("Q", _obj(["question", "why_unresolved"], {"question": LONG, "why_unresolved": LONG})),
}

FINDINGS_SCHEMA = _obj(["purpose"] + list(KINDS), {
    "purpose": {"type": "string", "minLength": 1, "maxLength": 1500},
    **{k: {"type": "array", "maxItems": 400, "items": schema} for k, (_, schema) in KINDS.items()},
})

_EARS = re.compile(
    r"^(?:(?:WHEN|WHILE|WHERE)\b.+?,?\s+THE\s+SYSTEM\s+SHALL\b|IF\b.+?\bTHEN\s+THE\s+SYSTEM\s+SHALL\b|THE\s+SYSTEM\s+SHALL\b)",
    re.I | re.S,
)


def organ_prefix(organ_id: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", organ_id.upper()) or "ORGAN"


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


def check_source(view: OrganView, src: dict) -> str | None:
    """None if the source holds, else the reason it fails."""
    path = src.get("file")
    lines = view.lines(path) if isinstance(path, str) else None
    if lines is None:
        return f"{path!r} is not a readable text file at commit {view.commit[:12]}"
    rng = src.get("lines")
    if not (isinstance(rng, list) and len(rng) == 2 and all(type(x) is int for x in rng)):
        return "lines must be [start, end] integers"
    start, end = rng
    if start < 1 or end < start:
        return f"bad line range {start}-{end}"
    if end > len(lines):
        return f"lines {start}-{end} run past the end of {path} ({len(lines)} lines)"
    if end - start + 1 > MAX_CITED_LINES:
        return f"range {start}-{end} is wider than {MAX_CITED_LINES} lines; cite the exact lines"
    quote = _norm(src.get("quote") or "")
    if len(quote.replace(" ", "")) < MIN_QUOTE_CHARS:
        return f"quote must contain at least {MIN_QUOTE_CHARS} non-space characters"
    if quote not in _norm("\n".join(lines[start - 1:end])):
        return f"quote not found in {path} lines {start}-{end}" + _quote_hint(lines, src.get("quote") or "", start, end)
    return None


def _quote_hint(lines: list[str], raw: str, start: int, end: int) -> str:
    """What is wrong with a quote that was not found, so the reader can fix it rather than guess. The check itself
    stays exact: this only says where the text really is, or that lines between the quoted ones were left out."""
    parts = [p for p in (_norm(x) for x in raw.splitlines()) if p]
    if not parts:
        return ""
    quote, n, seen = _norm(raw), len(parts), [_norm(x) for x in lines]
    for i, line in enumerate(seen):  # the whole quote, as written, somewhere else in the file
        if parts[0] in line and quote in _norm("\n".join(lines[i:i + n])):
            return f"; that text is at lines {i + 1}-{min(i + n, len(lines))}, so cite those lines"
    at, k = [], start - 1
    for p in parts:  # each quoted line is in the range, in order, but lines between them were left out
        while k < end and p not in seen[k]:
            k += 1
        if k >= end:
            break
        at.append(k)
        k += 1
    gaps = [a + 2 for a, b in zip(at, at[1:]) if b - a > 1]
    if len(at) == n and gaps:
        return (f"; its lines are there, but lines between them were left out (line {gaps[0]} first). Quote the lines "
                "exactly as they stand, every line in between included, or quote fewer lines")
    return ""


def _evidence(sources: list[dict]) -> tuple[list[str], str]:
    kinds = set()
    for s in sources:
        k = file_kind(s["file"])
        kinds.add("test" if k == "test" else "code" if k == "source" else "docs")
    confidence = "high" if {"code", "test"} <= kinds else "medium" if "code" in kinds else "low"
    order = ["code", "test", "docs"]
    return [k for k in order if k in kinds], confidence


def _key(kind: str, item: dict) -> str:
    field = {"rules": "ears", "entities": "name", "workflows": "name", "interfaces": "detail",
             "code_security": "problem", "obsolete": "what", "open_questions": "question"}[kind]
    return _norm(str(item.get(field, "")))


def _plain(name: str) -> str:
    return re.sub(r"[\W_]", "", str(name).lower())


def known_fields(facts: dict | None) -> dict[str, set[str]]:
    """Entity name to its field names, as Drain's parsers found them."""
    known: dict[str, set[str]] = {}
    for e in (facts or {}).get("data_model", []):
        fields = {_plain(n) for f in e["fields"] for n in (f["name"], f.get("column")) if n}
        for n in (e["name"], e.get("class_name")):
            if n:
                known.setdefault(_plain(n), set()).update(fields)
    return known


def unsupported_fields(view: OrganView, item: dict, known: dict[str, set[str]]) -> list[str]:
    cited = set(known.get(_plain(item.get("name", "")), ()))
    for src in item.get("sources", []):
        start, end = src["lines"]
        for word in re.findall(r"[\w-]+", "\n".join(view.lines(src["file"])[start - 1:end])):
            cited.add(_plain(word))
    return [f["name"] for f in item.get("fields", []) if _plain(f["name"]) not in cited]


def unshown_numbers(view: OrganView, item: dict) -> list[str]:
    """Numbers a rule states that stand in none of its cited lines: a constant's value, for example, where only
    the constant's name is cited."""
    said = re.findall(r"(?<![\w.])\d+(?:\.\d+)?(?![\w.]*\w)", item.get("ears", ""))
    shown: set[str] = set()
    for s in item.get("sources", []):
        a, b = s["lines"]
        shown |= set(re.findall(r"\d+(?:\.\d+)?", "\n".join((view.lines(s["file"]) or [])[a - 1:b])))
    return sorted({n for n in said if n not in shown})


def number_questions(view: OrganView, items: dict) -> list[dict]:
    """One open question for each rule that states a number its cited code does not show. The rule stays: the
    number may well be right, but nothing cited proves it."""
    return [{"question": f"Is {', '.join(n)} right in this rule: {r['ears'][:400]}",
             "why_unresolved": "the cited lines do not show that value"}
            for r in items.get("rules", []) if (n := unshown_numbers(view, r))]


def verify_findings(view: OrganView, findings: dict, facts: dict | None = None) -> tuple[dict, list[dict]]:
    """Returns (accepted items by kind, rejected claims). Accepted items are not yet numbered."""
    accepted: dict[str, list[dict]] = {k: [] for k in KINDS}
    rejected: list[dict] = []
    known = known_fields(facts)
    for kind in KINDS:
        seen: set[str] = set()
        for item in findings.get(kind, []):
            reasons = []
            key = _key(kind, item)
            if key in seen:
                reasons.append("duplicate of an earlier item")
            if kind == "rules" and not _EARS.match(item.get("ears", "").strip()):
                reasons.append("not in EARS form (WHEN/WHILE/WHERE/IF ... THE SYSTEM SHALL ...)")
            for i, src in enumerate(item.get("sources", [])):
                why = check_source(view, src)
                if why:
                    reasons.append(f"source {i + 1}: {why}")
            if kind == "entities" and not reasons:  # the sources hold, so their lines can be read
                if loose := unsupported_fields(view, item, known):
                    reasons.append("fields neither found by the parser for this entity nor written in the cited "
                                   f"lines: {', '.join(loose[:20])}")
            if reasons:
                rejected.append({"kind": kind, "claim": item, "reasons": reasons})
                continue
            seen.add(key)
            accepted[kind].append(item)
    return accepted, rejected


def finalize(organ_id: str, commit: str, accepted: dict) -> dict:
    """Number accepted items in a stable order and shape them for the dossier."""
    prefix = organ_prefix(organ_id)
    out: dict[str, list[dict]] = {}
    for kind, (letter, _) in KINDS.items():
        items = accepted.get(kind, [])

        def order(it: dict) -> tuple:
            s = (it.get("sources") or [{"file": "", "lines": [0, 0]}])[0]
            return (s["file"], s["lines"][0], _key(kind, it))

        rows = []
        for n, it in enumerate(sorted(items, key=order), 1):
            row = {"id": f"{prefix}-{letter}-{n:03d}"}
            for k, v in it.items():
                if k != "sources":
                    row[k] = v
            if "sources" in it:
                row["sources"] = [{"file": s["file"], "lines": list(s["lines"]), "quote": s["quote"],
                                   "commit": commit} for s in it["sources"]]
            if kind == "rules":
                row["evidence"], row["confidence"] = _evidence(it["sources"])
            rows.append(row)
        out[kind] = rows
    return out
