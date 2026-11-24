"""Shared pieces for the readers. A reader gets one file and returns a `Found`; it never runs organ code.

Two rules hold for every reader:
- A position comes from the parser or the scanner, never from searching for a name afterwards.
- What cannot be read (a computed name, an unknown construct) goes to `unread` with its line. It is
  never guessed and never dropped quietly.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache

import tree_sitter as ts

from ..index import _language


@dataclass
class Found:
    entities: list[dict] = field(default_factory=list)
    interfaces: list[dict] = field(default_factory=list)
    rules: list[dict] = field(default_factory=list)      # validation the code states outright
    changes: list[dict] = field(default_factory=list)    # migration steps, replayed by `schema.resolve`
    classes: list[dict] = field(default_factory=list)    # classes that only become entities once linked
    unread: list[dict] = field(default_factory=list)

    def add(self, other: "Found") -> "Found":
        for name in self.__dataclass_fields__:
            getattr(self, name).extend(getattr(other, name))
        return self


class Source:
    def __init__(self, path: str, data: bytes):
        self.path, self.data = path, data
        self.text = data.decode("utf-8", "replace")
        # Split on \n only: str.splitlines also breaks on form feeds and U+2028, which shifts every line
        # number after them away from what git, editors and tree-sitter report.
        self.lines = self.text.split("\n")
        self.found = Found()

    def cite(self, line: int) -> dict:
        quote = self.lines[line - 1].strip()[:300] if 0 < line <= len(self.lines) else ""
        return {"file": self.path, "line": line, "quote": quote}

    def entity(self, name: str, source: str, line: int, fields: list[dict], **more) -> dict:
        e = {"name": name, "source": source, **self.cite(line), "fields": fields, **more}
        self.found.entities.append(e)
        return e

    def column(self, name: str, type_: str, line: int, required: bool = False, **more) -> dict:
        kept = {k: v for k, v in more.items() if v is not None}
        return {"name": name, "type": type_, "required": required, "file": self.path, "line": line, **kept}

    def route(self, method: str, path: str, line: int, handler: str = "", **more) -> None:
        self.found.interfaces.append({"kind": "http-route", "method": method, "path": path, "handler": handler,
                                      **self.cite(line), **more})

    def rule(self, entity: str, field_: str, check: str, line: int, value=None) -> None:
        r = {"entity": entity, "field": field_, "check": check, **self.cite(line)}
        if value is not None:
            r["value"] = value
        self.found.rules.append(r)

    def change(self, op: str, table: str, line: int, **more) -> None:
        self.found.changes.append({"op": op, "table": table, **self.cite(line), **more})

    def unread(self, line: int, reason: str) -> None:
        self.found.unread.append({"file": self.path, "line": line, "reason": " ".join(reason.split())})


@lru_cache(maxsize=None)
def _lang(lang: str) -> ts.Language:
    return _language(lang)


def parse(lang: str, data: bytes) -> ts.Node:
    return ts.Parser(_lang(lang)).parse(data).root_node


def walk(node: ts.Node, *types: str):
    """Nodes in source order, only `types` when given."""
    stack = [node]
    while stack:
        n = stack.pop()
        if not types or n.type in types:
            yield n
        stack.extend(reversed(n.children))


def text(node: ts.Node | None) -> str:
    return node.text.decode("utf-8", "replace") if node is not None and node.text is not None else ""


def line(node: ts.Node) -> int:
    return node.start_point[0] + 1


def join(*parts: str) -> str:
    """One URL path from prefixes and a path."""
    return "/" + "/".join(p.strip("/") for p in parts if p and p.strip("/"))


def snake(name: str) -> str:
    out = []
    for i, c in enumerate(name):
        if c.isupper() and i and (not name[i - 1].isupper() or (i + 1 < len(name) and name[i + 1].islower())):
            if name[i - 1] != "_":
                out.append("_")
        out.append(c.lower())
    return "".join(out)
