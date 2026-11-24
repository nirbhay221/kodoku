"""SQL written inside program strings.

Literal pieces of a concatenation are kept on the lines they are written on and computed pieces are
dropped, so `"CREATE TABLE `" . $prefix . "sharing` (...)"` reads as table `sharing` at that line.
A table whose whole name is computed is reported as unread, not named by guesswork.
"""

from __future__ import annotations

import re

from .base import Source, line, text, walk

CREATE = re.compile(r"CREATE\s+(?:TEMP(?:ORARY)?\s+)?TABLE", re.I)
STRINGS = {"php": ("string", "encapsed_string", "heredoc", "nowdoc"), "java": ("string_literal",)}
PIECES = {"string_content", "string_fragment", "multiline_string_fragment"}
JOINS = {"binary_expression", "parenthesized_expression"}


def embedded(src: Source, root, lang: str) -> list[str]:
    """Appends SQL documents to `src.found.changes` as op "sql"; line numbers are the file's own."""
    kinds = STRINGS[lang]
    seen, documents = set(), []
    for node in walk(root, *kinds):
        if not CREATE.search(text(node)):
            continue
        top = node
        while top.parent is not None and top.parent.type in JOINS:
            top = top.parent
        if top.start_byte in seen:
            continue
        seen.add(top.start_byte)
        out, at, computed = [], 1, [False]

        def put(piece, value: str) -> None:
            nonlocal at
            here = line(piece)
            if here > at:
                out.append("\n" * (here - at))
                at = here
            out.append(value)
            at += value.count("\n")

        def visit(n) -> None:
            if n.type in kinds:
                before = len(out)
                for piece in walk(n):
                    if piece.type in PIECES:
                        put(piece, text(piece))
                    elif piece.type == "escape_sequence":
                        esc = text(piece)
                        put(piece, esc[1:] if esc[1:] in ("'", '"', "`", "\\") else " ")
                if len(out) == before:
                    put(n, "")
            elif n.type in JOINS:
                for c in n.named_children:
                    visit(c)
            else:
                computed[0] = True

        visit(top)
        sql = "".join(out)
        if re.search(r"CREATE\s+(?:TEMP(?:ORARY)?\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[`\"]?(?:[\w$]|\.\w)", sql, re.I) \
                and "(" in sql:
            src.change("sql", "", line(node), sql=sql)
            documents.append(sql)
        elif computed[0] or "(" in sql:
            src.unread(line(node), "SQL in code with a computed table name or body")
        # else: words like "could not create table" in a message, not SQL
    return documents
