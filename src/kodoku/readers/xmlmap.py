"""XML: Hibernate mappings, Liquibase changelogs, servlet mappings.

expat never fetches an external DTD. A file that declares entities is not read at all.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from xml.parsers import expat

from .base import Source, join

WANTED = re.compile(r"<(?:hibernate-mapping|databaseChangeLog|web-app)\b|<\w+:databaseChangeLog\b")


@dataclass
class Element:
    tag: str
    attrs: dict
    line: int
    kids: list["Element"] = field(default_factory=list)
    chars: str = ""

    def first(self, *tags: str) -> "Element | None":
        return next((k for k in self.kids if k.tag in tags), None)

    def all(self, tag: str):
        for k in self.kids:
            if k.tag == tag:
                yield k
            yield from k.all(tag)


class EntityRefused(ValueError):
    pass


def tree(data: bytes) -> Element:
    top = Element("", {}, 0)
    stack = [top]
    parser = expat.ParserCreate()

    def start(tag, attrs):
        e = Element(tag.split(":")[-1], attrs, parser.CurrentLineNumber)
        stack[-1].kids.append(e)
        stack.append(e)

    def chars(s):
        stack[-1].chars += s

    def refuse(*_):
        raise EntityRefused("entity declarations")

    parser.StartElementHandler = start
    parser.EndElementHandler = lambda _tag: stack.pop()
    parser.CharacterDataHandler = chars
    parser.EntityDeclHandler = refuse
    parser.Parse(data, True)
    return top


def _hibernate(src: Source, top: Element) -> None:
    for sub in top.all("subclass"):
        src.unread(sub.line, "subclass columns live in the parent's table; not merged")
    for cls in [*top.all("class"), *top.all("joined-subclass"), *top.all("union-subclass")]:
        fields, keys = [], []

        def member(e: Element, forced: bool = False) -> None:
            col = e.first("column")
            col_attrs = col.attrs if col else {}
            name = e.attrs.get("name")
            if not name:
                return
            not_null = forced or (e.attrs.get("not-null") or col_attrs.get("not-null")) == "true"
            generated = e.tag == "id" and e.first("generator") is not None
            length = e.attrs.get("length") or col_attrs.get("length") or ""
            fields.append(src.column(name, e.attrs.get("type") or e.attrs.get("class") or "", e.line,
                                     not_null and not generated, not_null=not_null,
                                     column=e.attrs.get("column") or col_attrs.get("name"),
                                     generated=True if generated else None,
                                     max_length=int(length) if length.isdigit() else None,
                                     references=e.attrs.get("class") if "many-to-one" in e.tag else None))

        for e in cls.kids:
            if e.tag == "id":
                member(e, True)
                keys += [e.attrs["name"]] if "name" in e.attrs else []
            elif e.tag == "composite-id":
                for k in e.kids:
                    if k.tag in ("key-property", "key-many-to-one"):
                        member(k, True)
                        keys.append(k.attrs.get("name", ""))
            elif e.tag in ("property", "many-to-one", "one-to-one", "version", "timestamp"):
                member(e)
            elif e.tag in ("natural-id", "properties"):
                for k in e.kids:
                    if k.tag in ("property", "many-to-one"):
                        member(k)
            elif e.tag == "join":
                src.unread(e.line, "columns joined from another table not merged")
            elif e.tag == "component":
                for k in e.kids:
                    if k.tag in ("property", "many-to-one"):
                        member(k)
        name = cls.attrs.get("name", "").split(".")[-1]
        src.entity(cls.attrs.get("table") or name, "hibernate", cls.line, fields, class_name=name, primary_key=keys)


def _liquibase(src: Source, top: Element) -> None:
    def column(e: Element, forced: bool = False) -> dict | None:
        name = e.attrs.get("name")
        if not name:
            return None
        c = e.first("constraints")
        ca = c.attrs if c else {}
        pk = ca.get("primaryKey") == "true"
        not_null = forced or pk or ca.get("nullable") == "false"
        default = next((v for k, v in e.attrs.items() if k.startswith("defaultValue")), None)
        auto = e.attrs.get("autoIncrement") == "true"
        kind = e.attrs.get("type", "")
        size = re.match(r"(?i)(?:n?(?:var)?char)\s*\((\d+)\)", kind)
        return src.column(name, kind, e.line, not_null and default is None and not auto, not_null=not_null,
                          default=default, generated=True if auto else None, primary_key=True if pk else None,
                          max_length=int(size.group(1)) if size else None)

    for cs in top.all("changeSet"):
        for op in cs.kids:
            a = op.attrs
            table = a.get("tableName", "")
            if op.tag == "createTable":
                fields = [f for e in op.kids if e.tag == "column" and (f := column(e))]
                src.change("create", table, op.line, fields=fields, source_kind="liquibase",
                           primary_key=[f["name"] for f in fields if f.get("primary_key")])
            elif op.tag == "addColumn":
                for e in op.kids:
                    if e.tag == "column" and (f := column(e)):
                        src.change("add", table, e.line, column=f)
            elif op.tag == "dropColumn":
                for n in [a.get("columnName"), *(e.attrs.get("name") for e in op.kids)]:
                    if n:
                        src.change("drop", table, op.line, column_name=n)
            elif op.tag == "renameColumn":
                src.change("rename", table, _attribute_line(src, op, "newColumnName"),
                           column_name=a.get("oldColumnName", ""),
                           new_name=a.get("newColumnName", ""))
            elif op.tag in ("addNotNullConstraint", "dropNotNullConstraint"):
                src.change("not-null", table, op.line, column_name=a.get("columnName", ""),
                           on=op.tag.startswith("add"))
            elif op.tag == "modifyDataType":
                src.change("retype", table, op.line, column_name=a.get("columnName", ""),
                           new_type=a.get("newDataType", ""))
            elif op.tag == "addPrimaryKey":
                src.change("primary-key", table, op.line,
                           primary_key=[c.strip() for c in a.get("columnNames", "").split(",")])
            elif op.tag == "renameTable":
                src.change("rename-table", a.get("oldTableName", ""), op.line, new_name=a.get("newTableName", ""))
            elif op.tag == "dropTable":
                src.change("drop-table", table, op.line)
            elif op.tag == "sql" and re.search(r"(?i)\b(create|alter|drop|rename)\s+table\b", op.chars):
                src.unread(op.line, "raw SQL inside a Liquibase change not applied")
            elif op.tag in ("sqlFile", "customChange", "mergeColumns", "createView", "executeCommand"):
                src.unread(op.line, f"{op.tag} not applied")


def _attribute_line(src: Source, el: Element, name: str) -> int:
    """expat gives the tag's first line; a long tag writes each attribute on a line of its own."""
    for n in range(el.line, len(src.lines) + 1):
        if re.search(rf"\b{name}\s*=", src.lines[n - 1]):
            return n
        if ">" in src.lines[n - 1]:
            break
    return el.line


def _servlets(src: Source, top: Element) -> None:
    classes = {}
    for s in top.all("servlet"):
        n, c = s.first("servlet-name"), s.first("servlet-class", "jsp-file")
        if n and c:
            classes[n.chars.strip()] = c.chars.strip()
    for m in top.all("servlet-mapping"):
        n = m.first("servlet-name")
        for p in m.all("url-pattern"):
            src.route("ANY", join(p.chars.strip()), p.line, classes.get(n.chars.strip() if n else "", ""))


def read(src: Source) -> None:
    if not WANTED.search(src.text):
        return
    try:
        top = tree(src.data)
    except EntityRefused:
        src.unread(1, "XML declares entities; refused")
        return
    except expat.ExpatError as e:
        src.unread(max(e.lineno, 1), "XML does not parse")
        return
    root = top.kids[0] if top.kids else top
    if root.tag == "hibernate-mapping":
        _hibernate(src, root)
    elif root.tag == "databaseChangeLog":
        _liquibase(src, root)
    elif root.tag == "web-app":
        _servlets(src, root)
