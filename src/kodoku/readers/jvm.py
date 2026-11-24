"""Java and Groovy: JPA (field or getter annotations, mapped superclasses), Cupboard (SMSSync), ODK
Aggregate relations, SQL in strings, servlets by annotation, and Grails domains and controllers.
"""

from __future__ import annotations

import re

from . import ddl
from .base import Source, join, line, parse, text, walk
from .scan import block_end, mask

RELATIONS = ("ManyToOne", "OneToMany", "OneToOne", "ManyToMany")


def annotations(node) -> dict[str, dict]:
    out: dict[str, dict] = {}
    mods = next((c for c in node.children if c.type == "modifiers"), None)
    for a in mods.named_children if mods is not None else []:
        if a.type not in ("annotation", "marker_annotation"):
            continue
        args: dict[str, str] = {}
        given = a.child_by_field_name("arguments")
        for x in given.named_children if given is not None else []:
            if x.type == "element_value_pair":
                args[text(x.child_by_field_name("key"))] = text(x.child_by_field_name("value")).strip('"')
            elif x.type not in ("line_comment", "block_comment"):
                args["value"] = text(x).strip('"')
        out[text(a.child_by_field_name("name")).split(".")[-1]] = args
    return out


def modifiers(node) -> list[str]:
    mods = next((c for c in node.children if c.type == "modifiers"), None)
    return [c.type for c in mods.children] if mods is not None else []


def _jpa(src: Source, name: str, type_: str, at: int, ann: dict) -> dict:
    col = ann.get("Column") or ann.get("JoinColumn") or {}
    has_id = "Id" in ann or "EmbeddedId" in ann
    not_null = col.get("nullable") == "false" or has_id or "NotNull" in ann
    generated = "GeneratedValue" in ann
    length = col.get("length", "")
    return src.column(name, type_, at, not_null and not generated, not_null=not_null,
                      generated=True if generated else None,
                      column=col.get("name") or col.get("value"),
                      max_length=int(length) if length.isdigit() else None,
                      relation=next((r for r in RELATIONS if r in ann), None),
                      primary_key=True if has_id else None)


def _class(src: Source, cls) -> None:
    name = text(cls.child_by_field_name("name"))
    ann = annotations(cls)
    sup = cls.child_by_field_name("superclass")
    base = re.sub(r"<.*", "", text(sup.named_children[0])).split(".")[-1] if sup is not None and sup.named_children else ""
    body = cls.child_by_field_name("body")
    members = body.named_children if body is not None else []
    fields, getters, odk, consts = [], {}, [], {}
    for m in members:
        if m.type == "field_declaration":
            mods, fann, type_ = modifiers(m), annotations(m), text(m.child_by_field_name("type"))
            for d in m.children_by_field_name("declarator"):
                fname, init, at = text(d.child_by_field_name("name")), d.child_by_field_name("value"), line(d)
                if "static" in mods:
                    if init is not None and init.type == "string_literal":
                        consts[fname] = text(init)[1:-1]
                    if init is not None and type_ == "DataField" and init.type == "object_creation_expression":
                        given = init.child_by_field_name("arguments")
                        odk.append(([a for a in given.named_children if not a.type.endswith("comment")], at, line(init)))
                elif "transient" not in mods and "Transient" not in fann:
                    fields.append(_jpa(src, fname, type_, at, fann))
        elif m.type == "method_declaration":
            gann = annotations(m)
            g = re.match(r"(?:get|is)([A-Z]\w*)$", text(m.child_by_field_name("name")))
            if g:
                prop = g.group(1)
                prop = prop if prop[:2].isupper() else prop[0].lower() + prop[1:]
                name_node = m.child_by_field_name("name")
                getters[prop] = (gann, text(m.child_by_field_name("type")), line(name_node))
    persistent = {"Entity", "MappedSuperclass", "Embeddable"} & set(ann)
    if persistent:
        # Annotations on getters (property access) override what the bare field says.
        by_name = {f["name"]: i for i, f in enumerate(fields)}
        property_access = any("Id" in g[0] for g in getters.values())
        for prop, (gann, type_, at) in getters.items():
            if "Transient" in gann:
                if prop in by_name:
                    fields[by_name[prop]] = None
                continue
            if not ({"Column", "Id", "JoinColumn", "NotNull", *RELATIONS} & set(gann)) and not (
                    property_access and prop not in by_name and prop != "class"):
                continue
            f = _jpa(src, prop, type_, at, gann)
            if prop in by_name:
                fields[by_name[prop]] = f
            else:
                fields.append(f)
        fields = [f for f in fields if f]
    package = re.search(r"^\s*package\s+([\w.]+)", src.text, re.M)
    record = {"name": name, "package": package.group(1) if package else "", "extends": base, "fields": fields,
              **src.cite(line(cls.child_by_field_name("name")))}
    if "Entity" in ann:
        table = ann.get("Table", {}).get("name") or ann["Entity"].get("name") or name
        src.entity(table, "jpa", line(cls.child_by_field_name("name")), fields, class_name=name,
                   package=record["package"], extends=base,
                   primary_key=[f["name"] for f in fields if f.get("primary_key")])
    src.found.classes.append({**record, "source": "java-class", "mapped": "MappedSuperclass" in ann})

    if odk:
        out = []
        for args, at, init_at in odk:
            col = text(args[0])[1:-1] if args and args[0].type == "string_literal" else consts.get(text(args[0])) if args else None
            if col is None:
                src.unread(at, "DataField with a computed name")
                continue
            nullable = text(args[2]) != "false" if len(args) > 2 else True
            size = re.match(r"(\d+)L?$", text(args[3])) if len(args) > 3 else None
            kind = text(args[1]).split(".")[-1] if len(args) > 1 else ""
            out.append(src.column(col, kind, init_at, not nullable, not_null=not nullable,
                                  max_length=int(size.group(1)) if size else None))
        table = consts.get("TABLE_NAME")
        src.entity(table or name, "odk-relation", line(cls.child_by_field_name("name")), out,
                   table_stated=bool(table))


def _registrations(src: Source, root) -> None:
    """Cupboard stores the classes given to register(); SMSSync lists them in an array first."""
    for call in walk(root, "method_invocation"):
        if text(call.child_by_field_name("name")) != "register":
            continue
        for c in walk(call.child_by_field_name("arguments"), "class_literal"):
            src.found.classes.append({"source": "cupboard-registration", "name": text(c)[:-len(".class")], "fields": [],
                                      **src.cite(line(c))})
    for d in walk(root, "variable_declarator"):
        if "ENTITIES" not in text(d.child_by_field_name("name")).upper():
            continue
        for c in walk(d, "class_literal"):
            src.found.classes.append({"source": "cupboard-registration", "name": text(c)[:-len(".class")], "fields": [],
                                      **src.cite(line(c))})


def java(src: Source) -> None:
    root = parse("java", src.data)
    for cls in walk(root, "class_declaration"):
        _class(src, cls)
        web = annotations(cls).get("WebServlet")
        if web:
            for path in re.findall(r"/[^\"\s,{}]*", web.get("urlPatterns") or web.get("value") or ""):
                src.route("ANY", path, line(cls), text(cls.child_by_field_name("name")))
    if "cupboard" in src.text.lower():
        _registrations(src, root)
    if ddl.CREATE.search(src.text):
        ddl.embedded(src, root, "java")


# --- Grails ------------------------------------------------------------------------------------

_PROPERTY = re.compile(r"^[ \t]*(?!return\b|def\b|static\b|private\b|package\b|import\b|throw\b|new\b)"
                       r"([A-Za-z][\w.]*(?:<[\w<>, .?]+>)?(?:\[\])?)[ \t]+([a-z_]\w*)[ \t]*(=[^=\n][^\n]*)?;?[ \t]*\r?$", re.M)


def groovy(src: Source) -> None:
    path = "/" + src.path
    code = mask(src.text, "groovy")

    def at(pos: int) -> int:
        return code.count("\n", 0, pos) + 1

    head = re.search(r"\bclass\s+(\w+)[^{]*\{", code)
    if "/grails-app/conf/" in path or path.endswith("UrlMappings.groovy"):
        if not path.endswith("UrlMappings.groovy"):
            return
        for m in re.finditer(r"^[ \t]*([\"'])(/[^\"'\n]*)\1[ \t]*(\(|\{)", src.text, re.M):
            if code[m.start(1)] in "\"'":  # not inside a comment
                src.route("ANY", m.group(2), at(m.start(1)))
        return
    if not head:
        return
    name, end = head.group(1), block_end(code, head.end() - 1)
    depth = _depths(code, head.end(), end)
    if "/grails-app/domain/" in path:
        nullable, blocks = set(), list(re.finditer(r"static\s+(?:def\s+)?constraints\s*=\s*\{", code[head.end():end]))
        for b in blocks:
            a = head.end() + b.end() - 1
            for c in re.finditer(r"^[ \t]*(\w+)[ \t]*\(?[ \t]*(\w+[ \t]*:[^\n]*)", code[a:block_end(code, a)], re.M):
                where = at(a + c.start(1))
                options = src.text[a + c.start(2):a + c.end(2)].rstrip(" )\r")
                if re.search(r"nullable\s*:\s*true", options):
                    nullable.add(c.group(1))
                for k, v in re.findall(r"(\w+)\s*:\s*(\[[^\]]*\]|\"[^\"]*\"|'[^']*'|[^,]+)", options):
                    if k != "validator":
                        src.rule(name, c.group(1), k, where, v.strip())
        fields = [src.column("id", "Long", at(head.start(1)), False, not_null=True, generated=True, implicit=True)]
        for m in _PROPERTY.finditer(code, head.end(), end):
            if depth[m.start(2) - head.end()]:
                continue
            needed = m.group(2) not in nullable
            fields.append(src.column(m.group(2), m.group(1), at(m.start(2)), needed and not m.group(3),
                                     not_null=needed))
        sup = re.search(r"\bextends\s+(\w+)", head.group())
        src.entity(name, "grails", at(head.start(1)), fields, extends=sup.group(1) if sup else "",
                   primary_key=["id"])
    elif "/grails-app/controllers/" in path and name.endswith("Controller"):
        base = name[:-len("Controller")]
        base = base[:1].lower() + base[1:]
        for m in re.finditer(r"^[ \t]*def[ \t]+([a-zA-Z]\w*)[ \t]*(=[ \t]*\{|\([^)\n]*\)[ \t]*\{)", code[head.end():end], re.M):
            if depth[m.start(1)] == 0:
                src.route("ANY", join(base, "" if m.group(1) == "index" else m.group(1)), at(head.end() + m.start(1)),
                          f"{name}.{m.group(1)}")


def _depths(code: str, start: int, end: int) -> list[int]:
    out, d = [], 0
    for c in code[start:end]:
        out.append(d)
        d += (c == "{") - (c == "}")
    return out + [d]
