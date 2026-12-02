"""A Python module written a section at a time.

A raised organ's implementation can run to thousands of lines. Written as one tool call, a reply can be cut off
at the output limit (or, on Kiro, by the time limit) and every failing test means writing all of it again. So the
agent puts named sections (one per top-level function or class, plus a header for imports), code joins them in
order, and a fix replaces only the section that is wrong. A whole module sent at once still works.
"""

from __future__ import annotations

import ast
import re

from .agent import Tool, ToolFailure

SECTION = re.compile(r"^[a-z_][a-z0-9_]{0,63}$")
MAX_SECTION_CHARS = 15000  # under the agent's tool-result limit, so view_source never cuts a section
MAX_SECTIONS = 200


def split_module(source: str) -> list[tuple[str, str]]:
    """Top-level definitions as (name, code) in file order: the code before the first one is the header, a run of
    other statements between definitions is its own section. Comments and decorators stay with what follows.
    Code that does not parse is one section, so nothing is lost."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return [("module", source.strip("\n"))] if source.strip() else []
    lines = source.splitlines()
    starts: list[tuple[int, str]] = []  # (0-based first line, name)
    seen: dict[str, int] = {}

    def name_for(base: str) -> str:
        base = re.sub(r"[^a-z0-9_]", "_", base.lower())[:56] or "part"
        base = base if base[0].isalpha() or base[0] == "_" else "s_" + base
        seen[base] = seen.get(base, 0) + 1
        return base if seen[base] == 1 else f"{base}_{seen[base]}"

    prev_def = None
    for node in tree.body:
        is_def = isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        first = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])]) - 1
        if is_def:
            starts.append((first, name_for(node.name)))
        elif prev_def is not False:  # the start of a run of plain statements
            starts.append((first, name_for("header" if not starts else "code")))
        prev_def = is_def
    if not starts:
        return [("header", source.strip("\n"))] if source.strip() else []
    starts[0] = (0, starts[0][1])  # leading comments and the docstring belong to the first section
    out = []
    for i, (begin, name) in enumerate(starts):
        end = starts[i + 1][0] if i + 1 < len(starts) else len(lines)
        # comment lines just above the next section belong to it, not to this one
        while i + 1 < len(starts) and end > begin + 1 and lines[end - 1].lstrip().startswith(("#", "@")):
            end -= 1
            starts[i + 1] = (end, starts[i + 1][1])
        out.append((name, "\n".join(lines[begin:end]).strip("\n")))
    return [(n, c) for n, c in out if c.strip()]


class SourceDraft:
    def __init__(self, source: str | None = None):
        self.sections: dict[str, str] = dict(split_module(source)) if source else {}

    def put(self, name: str, code: str) -> str:
        if not SECTION.match(name):
            raise ToolFailure(f"section name {name!r} must be lower case letters, digits and _")
        if name not in self.sections and len(self.sections) >= MAX_SECTIONS:
            raise ToolFailure(f"at most {MAX_SECTIONS} sections")
        new = name not in self.sections
        self.sections[name] = code.strip("\n")
        return f"{'added' if new else 'replaced'} {name}; {len(self.sections)} sections, {self.source().count(chr(10))} lines"

    def remove(self, names: list[str]) -> str:
        gone = [n for n in names if self.sections.pop(n, None) is not None]
        missing = sorted(set(names) - set(gone))
        return f"removed {len(gone)}" + (f"; no section {missing}" if missing else "") + f"; {len(self.sections)} left"

    def source(self) -> str:
        return "\n\n\n".join(self.sections.values()) + "\n" if self.sections else ""

    def summary(self) -> str:
        if not self.sections:
            return "the draft is empty"
        return "sections in order: " + ", ".join(f"{n} ({c.count(chr(10)) + 1} lines)" for n, c in self.sections.items())


def source_tools(d: SourceDraft) -> list[Tool]:
    return [
        Tool("put_section", "Add a section of the module, or replace the section with that name. One top-level "
             "function or class per section, plus a header section for imports and constants. Sections are joined "
             "in the order they were first put, so put the header first.",
             {"type": "object", "additionalProperties": False, "required": ["name", "code"], "properties": {
                 "name": {"type": "string", "pattern": SECTION.pattern},
                 "code": {"type": "string", "minLength": 1, "maxLength": MAX_SECTION_CHARS}}},
             lambda a: d.put(a["name"], a["code"])),
        Tool("remove_sections", "Remove sections by name.",
             {"type": "object", "additionalProperties": False, "required": ["names"], "properties": {
                 "names": {"type": "array", "minItems": 1, "maxItems": MAX_SECTIONS,
                           "items": {"type": "string", "maxLength": 64}}}},
             lambda a: d.remove(a["names"])),
        Tool("view_source", "Without a name: the sections in order with their sizes. With a name: that section's "
             "code.", {"type": "object", "additionalProperties": False,
                       "properties": {"name": {"type": "string", "maxLength": 64}}},
             lambda a: (d.sections.get(a["name"]) or f"no section {a['name']!r}; {d.summary()}")
             if a.get("name") else d.summary()),
    ]


# submit with no arguments submits the draft; a whole module in "source" replaces it
SUBMIT_SOURCE_SCHEMA = {"type": "object", "additionalProperties": False, "properties": {
    "source": {"type": "string", "minLength": 1, "maxLength": 120000}}}
