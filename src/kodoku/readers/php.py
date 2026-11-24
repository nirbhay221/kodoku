"""PHP: Kohana and Eloquent models, Phinx and Laravel migrations, validation rules, Laravel and Lumen
routes, Sahana-family module dispatch, xajax handlers, and SQL written inside strings.
"""

from __future__ import annotations

import re

from . import ddl
from .base import Source, join, line, parse, snake, text, walk

CALLS = ("member_call_expression", "nullsafe_member_call_expression", "scoped_call_expression")
LARAVEL_KEYS = {"id", "increments", "bigIncrements", "mediumIncrements", "smallIncrements", "tinyIncrements"}
LARAVEL_REFS = {"foreignId", "foreignUuid", "foreignUlid"}
# Column types from Illuminate/Database/Schema/Blueprint.php (12.x), plus types older releases had.
LARAVEL_COLUMNS = set("""char string tinyText text mediumText longText integer tinyInteger smallInteger mediumInteger
bigInteger unsignedInteger unsignedTinyInteger unsignedSmallInteger unsignedMediumInteger unsignedBigInteger float
double decimal unsignedFloat unsignedDouble unsignedDecimal boolean enum set json jsonb date dateTime dateTimeTz time
timeTz timestamp timestampTz year binary uuid ulid ipAddress macAddress geometry geography point lineString polygon
geometryCollection multiPoint multiLineString multiPolygon computed vector tsvector rawColumn foreignId foreignUuid
foreignUlid""".split())
LARAVEL_SKIP = {"index", "unique", "primary", "foreign", "dropForeign", "dropIndex", "dropUnique", "engine",
                "dropPrimary", "spatialIndex", "fullText", "comment", "renameIndex", "dropFullText",
                "dropSpatialIndex", "rawIndex", "vectorIndex", "innoDb", "charset", "collation", "temporary",
                "dropForeignIdFor", "dropConstrainedForeignIdFor"}
STAMPS = {"timestamps", "timestampsTz", "nullableTimestamps", "nullableTimestampsTz", "datetimes"}
MORPHS = {"morphs", "numericMorphs", "uuidMorphs", "ulidMorphs"}
is_test = re.compile(r"/(tests?|specs?)/")
VERBS = ("get", "post", "put", "patch", "delete", "options", "any")


def value(node):
    """A literal (string, number, bool, list or dict), or None when computed."""
    if node is None:
        return None
    t = node.type
    if t == "argument" and node.named_children:
        return value(node.named_children[-1])
    if t in ("string", "encapsed_string"):
        if any(c.type not in ("string_content", "escape_sequence") for c in node.named_children):
            return None
        return "".join(text(c) for c in node.named_children)
    if t == "integer":
        try:
            return int(text(node), 0)
        except ValueError:
            return None
    if t == "boolean":
        return text(node).lower() == "true"
    if t == "array_creation_expression":
        items, pairs = [], {}
        for e in node.named_children:
            if e.type != "array_element_initializer":
                continue
            kids = [c for c in e.named_children if c.type != "comment"]
            if len(kids) == 2:
                pairs[value(kids[0])] = value(kids[1])
            elif kids:
                items.append(value(kids[0]))
        if not pairs:
            return items
        pairs.update({i: v for i, v in enumerate(items)})
        return pairs
    return None


def arguments(call) -> list:
    a = call.child_by_field_name("arguments")
    return [c.named_children[-1] for c in a.named_children if c.type == "argument" and c.named_children] if a is not None else []


def chain(call) -> tuple[list[tuple[str, list, int]], object]:
    """`x->a()->b()` gives ([a, b], x), each step with its arguments and the line of its own name."""
    steps = []
    node = call
    while node is not None and node.type in CALLS:
        name = node.child_by_field_name("name")
        steps.append((text(name), arguments(node), line(name) if name is not None else line(node)))
        node = node.child_by_field_name("scope" if node.type == "scoped_call_expression" else "object")
    return steps[::-1], node


def outer_calls(root):
    """The last call of every chain."""
    for n in walk(root, *CALLS):
        if n.parent is None or n.parent.type not in CALLS or n.parent.child_by_field_name("object") != n:
            yield n


def properties(cls) -> dict:
    out = {}
    body = cls.child_by_field_name("body")
    for member in body.named_children if body is not None else []:
        if member.type != "property_declaration":
            continue
        for el in member.named_children:
            if el.type == "property_element":
                name = el.child_by_field_name("name")
                default = el.child_by_field_name("default_value")
                if default is None and el.named_child_count > 1:
                    default = el.named_children[-1]
                    if default.type == "property_initializer" and default.named_children:
                        default = default.named_children[0]
                out[text(name).lstrip("$")] = (default, line(el))
    return out


def _models(src: Source, root) -> None:
    for cls in walk(root, "class_declaration"):
        name = text(cls.child_by_field_name("name"))
        base = next((text(c.named_children[0]) for c in cls.named_children
                     if c.type == "base_clause" and c.named_children), "")
        short = base.split("\\")[-1]
        props = properties(cls)
        kohana2 = name.endswith("_Model") and re.match(r"ORM", short)
        kohana3 = name.startswith("Model_") and re.match(r"(Kohana_)?ORM", short)
        if kohana2 or kohana3:
            stated = props.get("table_name") or props.get("_table_name")
            table = value(stated[0]) if stated else None
            relations = []
            for kind in ("has_many", "has_one", "belongs_to", "has_and_belongs_to_many"):
                found = props.get(kind) or props.get("_" + kind)
                listed = value(found[0]) if found else None
                if isinstance(listed, str):
                    listed = [listed]
                if isinstance(listed, dict):
                    listed = [v if isinstance(k, int) else k for k, v in listed.items()]
                relations += [{"kind": kind, "to": t, "line": found[1]} for t in listed or [] if isinstance(t, str)]
            guessed = (name[:-len("_Model")] if kohana2 else name[len("Model_"):]).lower()
            src.found.classes.append({"name": name, "source": "kohana-orm", "table": table or guessed,
                                      "table_stated": bool(table), "relations": relations, "fields": [],
                                      **src.cite(line(cls))})
        elif short in ("Model", "Eloquent", "BaseModel", "ResourceModel", "StaticModel", "Authenticatable") and (
                "fillable" in props or "table" in props):
            stated = value(props["table"][0]) if "table" in props else None
            table = stated if isinstance(stated, str) else snake(name) + ("" if name.endswith("s") else "s")
            fields = []
            node = props.get("fillable", (None, 0))[0]
            for el in node.named_children if node is not None and node.type == "array_creation_expression" else []:
                kids = [c for c in el.named_children if c.type != "comment"]
                if len(kids) == 1 and isinstance(value(kids[0]), str):
                    fields.append(src.column(value(kids[0]), "unknown", line(kids[0])))
            src.entity(table, "eloquent", line(cls), fields, class_name=name, table_stated=isinstance(stated, str))


def _rules(src: Source, root) -> None:
    for call in walk(root, "member_call_expression"):
        kind = text(call.child_by_field_name("name"))
        if kind not in ("add_rules", "set_rules", "rule"):
            continue
        args = arguments(call)
        field_ = value(args[0]) if args else None
        if not isinstance(field_, str) or len(args) < 2:
            continue
        owner = call.parent
        while owner is not None and owner.type != "class_declaration":
            owner = owner.parent
        entity = re.sub(r"_(Model|Controller|Core)$|^(Model|Controller)_", "",
                        text(owner.child_by_field_name("name")) if owner is not None else "").lower()
        at = line(call.child_by_field_name("name"))
        # add_rules(field, rule, rule); set_rules(field, label, "rule|rule"); rule(field, rule, params)
        given = args[2:3] if kind == "set_rules" else args[1:2] if kind == "rule" else args[1:]
        for a in given:
            v = value(a)
            if not isinstance(v, str):
                src.rule(entity, field_, "custom", at, text(a)[:120])
                continue
            for part in v.split("|") if kind == "set_rules" else [v]:
                m = re.match(r"^([\w:.\\]+)\[(.*)\]$", part)
                params = text(args[2])[:120] if kind == "rule" and len(args) > 2 else None
                if part:
                    src.rule(entity, field_, m.group(1) if m else part, at, m.group(2) if m else params)


def _phinx(src: Source, root) -> None:
    for fn in walk(root, "method_declaration"):
        if text(fn.child_by_field_name("name")) == "down":
            continue
        variables: dict[str, tuple[str, dict]] = {}
        pending: dict[str, list] = {}
        for call in outer_calls(fn):
            steps, start = chain(call)
            table, options, key = None, {}, ""
            if steps and steps[0][0] == "table" and text(start) == "$this":
                args = steps[0][1]
                table = value(args[0]) if args else None
                options = value(args[1]) if len(args) > 1 and isinstance(value(args[1]), dict) else {}
                if not isinstance(table, str):
                    src.unread(steps[0][2], "table with a computed name")
                    continue
                steps = steps[1:]
                key = table
                parent = call.parent
                if parent is not None and parent.type == "assignment_expression":
                    variables[text(parent.child_by_field_name("left"))] = (table, options)
            elif start is not None and text(start) in variables:
                table, options = variables[text(start)]
                key = table
            if not table:
                continue
            todo = pending.setdefault(key, [])
            for name, args, at in steps:
                v = [value(a) for a in args]
                if name == "addColumn" and v and isinstance(v[0], str):
                    o = v[2] if len(v) > 2 and isinstance(v[2], dict) else {}
                    not_null = o.get("null") is not True
                    has_default = o.get("default") is not None
                    todo.append(("add", at, {"column": src.column(
                        v[0], str(v[1] if len(v) > 1 else ""), line(args[0]), not_null and not has_default, not_null=not_null,
                        default=o.get("default"), max_length=o.get("limit") if type(o.get("limit")) is int else None)}))
                elif name == "addTimestamps":
                    for n in ("created_at", "updated_at"):
                        todo.append(("add", at, {"column": src.column(n, "timestamp", at)}))
                elif name == "removeColumn" and v and isinstance(v[0], str):
                    todo.append(("drop", at, {"column_name": v[0]}))
                elif name == "renameColumn" and len(v) > 1 and all(isinstance(x, str) for x in v[:2]):
                    todo.append(("rename", at, {"column_name": v[0], "new_name": v[1]}))
                elif name == "changeColumn" and v and isinstance(v[0], str):
                    o = v[2] if len(v) > 2 and isinstance(v[2], dict) else {}
                    not_null = o.get("null") is not True
                    todo.append(("modify", at, {"column": src.column(
                        v[0], str(v[1] if len(v) > 1 else ""), line(args[0]), not_null and o.get("default") is None,
                        not_null=not_null)}))
                elif name in ("addColumn", "removeColumn", "renameColumn", "changeColumn"):
                    src.unread(at, f"{name} of {table} with a computed name")
                elif name in ("rename", "renameTable") and v and isinstance(v[0], str):
                    src.change("rename-table", table, at, new_name=v[0])
                elif name == "drop":
                    src.change("drop-table", table, at)
                elif name == "create":
                    fields, pk = [], options.get("primary_key")
                    keys = [pk] if isinstance(pk, str) else pk if isinstance(pk, list) else []
                    if options.get("id") is not False:
                        id_name = options["id"] if isinstance(options.get("id"), str) else "id"
                        fields.append(src.column(id_name, "integer", at, False, not_null=True, generated=True,
                                                 implicit=True))
                        keys = keys or [id_name]
                    fields += [d["column"] for op, _, d in todo if op == "add"]
                    src.change("create", table, at, fields=fields, primary_key=keys, source_kind="phinx")
                    todo.clear()
                elif name in ("save", "update"):
                    for op, where, data in todo:
                        src.change(op, table, where, **data)
                    todo.clear()


def _schema_call(call) -> bool:
    """Schema::create(...), or Schema::connection('x')->create(...)."""
    if call.type == "scoped_call_expression":
        return text(call.child_by_field_name("scope")).split("\\")[-1] == "Schema" \
            and text(call.child_by_field_name("name")) != "connection"
    inner = call.child_by_field_name("object")
    return inner is not None and inner.type == "scoped_call_expression" \
        and text(inner.child_by_field_name("scope")).split("\\")[-1] == "Schema" \
        and text(inner.child_by_field_name("name")) == "connection"


def _laravel(src: Source, root) -> None:
    for call in walk(root, "scoped_call_expression", "member_call_expression"):
        if not _schema_call(call):
            continue
        method = call.parent
        while method is not None and method.type != "method_declaration":
            method = method.parent
        if method is not None and text(method.child_by_field_name("name")) == "down":
            continue
        kind, args, at = text(call.child_by_field_name("name")), arguments(call), line(call)
        table = value(args[0]) if args else None
        if kind not in ("create", "table", "dropIfExists", "drop", "rename"):
            continue
        if not isinstance(table, str):
            src.unread(at, f"Schema::{kind} with a computed name")
            continue
        if kind in ("drop", "dropIfExists"):
            src.change("drop-table", table, at)
            continue
        if kind == "rename":
            if len(args) > 1 and isinstance(value(args[1]), str):
                src.change("rename-table", table, at, new_name=value(args[1]))
            continue
        steps_out, keys = [], []
        body = args[1].child_by_field_name("body") if len(args) > 1 else None
        for st in body.named_children if body is not None else []:
            if st.type != "expression_statement" or not st.named_children or st.named_children[0].type not in CALLS:
                if st.type not in ("expression_statement", "comment"):
                    src.unread(line(st), f"{st.type} inside {table} not applied")
                continue
            steps, _ = chain(st.named_children[0])
            if not steps:
                continue
            name, a, where = steps[0]
            mods = {s[0]: s[1] for s in steps[1:]}
            v = [value(x) for x in a]
            first = v[0] if v else None
            not_null = "nullable" not in mods
            has_default = "default" in mods or "useCurrent" in mods
            made = []
            if name in LARAVEL_KEYS:
                col = first if isinstance(first, str) else "id"
                keys.append(col)
                made = [src.column(col, name, where, False, not_null=True, generated=True)]
            elif name in STAMPS:
                made = [src.column(n, "timestamp", where) for n in ("created_at", "updated_at")]
            elif name in ("softDeletes", "softDeletesTz", "softDeletesDatetime"):
                made = [src.column(first if isinstance(first, str) else "deleted_at", "timestamp", where)]
            elif name == "rememberToken":
                made = [src.column("remember_token", "string", where)]
            elif (name in MORPHS or name[len("nullable"):] in {m[0].upper() + m[1:] for m in MORPHS}) \
                    and isinstance(first, str):
                made = [src.column(first + s, "morph", where, name in MORPHS) for s in ("_id", "_type")]
            elif name in ("dropTimestamps", "dropTimestampsTz", "dropSoftDeletes", "dropSoftDeletesTz",
                          "dropRememberToken", "dropMorphs", "dropConstrainedForeignId"):
                gone = {"dropRememberToken": ["remember_token"], "dropMorphs": [f"{first}_id", f"{first}_type"],
                        "dropConstrainedForeignId": [first]}.get(
                    name, ["deleted_at"] if "SoftDeletes" in name else ["created_at", "updated_at"])
                if name in ("dropMorphs", "dropConstrainedForeignId") and not isinstance(first, str):
                    src.unread(where, f"{name} with a computed name")
                for n in gone if isinstance(first, str) or name not in ("dropMorphs", "dropConstrainedForeignId") else []:
                    steps_out.append(("drop", where, {"column_name": n}))
            elif name == "dropColumn":
                for n in first if isinstance(first, list) else v:
                    if isinstance(n, str):
                        steps_out.append(("drop", where, {"column_name": n}))
            elif name == "renameColumn" and len(v) > 1 and all(isinstance(x, str) for x in v[:2]):
                steps_out.append(("rename", where, {"column_name": v[0], "new_name": v[1]}))
            elif name in LARAVEL_SKIP:
                if name == "primary":
                    keys += [x for x in (first if isinstance(first, list) else [first]) if isinstance(x, str)]
            elif name in LARAVEL_COLUMNS and isinstance(first, str):
                if "primary" in mods:
                    keys.append(first)
                size = v[1] if len(v) > 1 and type(v[1]) is int and name in ("string", "char") else None
                made = [src.column(first, name, where, not_null and not has_default, not_null=not_null,
                                   max_length=size, references=True if name in LARAVEL_REFS else None)]
            else:
                src.unread(where, f"{name} inside {table} not understood")
            for f in made:
                steps_out.append(("modify" if "change" in mods else "add", where, {"column": f}))
        if kind == "create":
            src.change("create", table, at, fields=[d["column"] for op, _, d in steps_out if op == "add"],
                       primary_key=keys, source_kind="laravel-migration")
        else:
            for op, where, data in steps_out:
                src.change(op, table, where, **data)


def _group_prefix(call) -> str:
    prefixes = []
    node = call.parent
    while node is not None:
        if node.type in CALLS and text(node.child_by_field_name("name")) == "group":
            steps, _ = chain(node)
            for name, args, _ in steps:
                v = value(args[0]) if args else None
                if name == "group" and isinstance(v, dict) and isinstance(v.get("prefix"), str):
                    prefixes.append(v["prefix"])
                elif name == "prefix" and isinstance(v, str):
                    prefixes.append(v)
        node = node.parent
    return join(*reversed(prefixes))


def _routes(src: Source, root) -> None:
    if not re.search(r"(^|/)(routes|Http)(/|\.php$)|routes?\.php$", src.path):
        return
    for call in walk(root, *CALLS):
        owner = call.child_by_field_name("scope") or call.child_by_field_name("object")
        while owner is not None and owner.type in CALLS:
            owner = owner.child_by_field_name("scope") or owner.child_by_field_name("object")
        if not re.search(r"^(\\?(Illuminate\\Support\\Facades\\)?Route|\$router|\$app|\$api|\$this->router)", text(owner)):
            continue
        kind = text(call.child_by_field_name("name"))
        args, at = arguments(call), line(call.child_by_field_name("name"))
        if kind not in VERBS + ("resource", "apiResource", "match") or len(args) < 2:
            continue
        v = [value(a) for a in args[:3]]
        verbs, path, target = ([kind.upper()], v[0], args[1])
        if kind == "match" and len(args) > 2:
            verbs, path, target = ([str(x).upper() for x in v[0]] if isinstance(v[0], list) else ["ANY"]), v[1], args[2]
        if not isinstance(path, str):
            src.unread(at, "route with a computed path")
            continue
        handler = value(target) if isinstance(value(target), str) else text(target)[:80]
        base = join(_group_prefix(call), path)
        if kind in ("resource", "apiResource"):
            for verb, tail in (("GET", ""), ("POST", ""), ("GET", "{id}"), ("PUT", "{id}"), ("DELETE", "{id}")):
                src.route(verb, join(base, tail), at, handler)
        else:
            for verb in verbs:
                src.route(verb, base, at, handler)


def _sahana(src: Source, root) -> None:
    """index.php?mod=<m>&act=<a> calls shn_<m>_<a>; a stream (&stream=<s>) calls shn_<s>_<m>_<a>."""
    m = re.search(r"(?:^|/)mod/([^/]+)/(main|stream)\.inc$", src.path)
    if m:
        module = m.group(1)
        pattern = re.compile(rf"^shn_(?:([A-Za-z0-9]+)_)?{re.escape(module)}_(\w+)$")
        for fn in walk(root, "function_definition"):
            name = text(fn.child_by_field_name("name"))
            hit = pattern.match(name)
            if hit:
                stream, action = hit.groups()
                query = f"/index.php?mod={module}&act={action}" + (f"&stream={stream}" if stream else "")
                src.route("ANY", query, line(fn), name)
    if "xajax" in src.text:
        for call in walk(root, "member_call_expression"):
            if text(call.child_by_field_name("name")) not in ("registerFunction", "register"):
                continue
            if "xajax" not in text(call.child_by_field_name("object")).lower():
                continue
            args = arguments(call)
            v = value(args[-1]) if args else None
            if isinstance(v, str):
                src.found.interfaces.append({"kind": "ajax-handler", "path": v, "handler": v, **src.cite(line(call))})
            elif args:
                src.unread(line(call), "ajax handler with a computed name")
        for call in walk(root, "function_call_expression"):
            args = arguments(call)
            if len(args) < 2 or text(call.child_by_field_name("function")) != "array_push" or "xajax" not in text(args[0]):
                continue
            for a in args[1:]:
                if isinstance(value(a), str):
                    src.found.interfaces.append({"kind": "ajax-handler", "path": value(a), "handler": value(a),
                                                 **src.cite(line(a))})


def _page(src: Source, root) -> None:
    """A script that reads the request outside any function or class is itself an entry point."""
    if not src.path.lower().endswith(".php") or is_test.search("/" + src.path.lower()):
        return
    for v in walk(root, "variable_name"):
        if text(v) not in ("$_GET", "$_POST", "$_REQUEST"):
            continue
        up = v.parent
        while up is not None and up.type not in ("function_definition", "method_declaration", "class_declaration"):
            up = up.parent
        if up is None:
            src.found.interfaces.append({"kind": "php-script", "path": "/" + src.path, **src.cite(line(v))})
            return


def read(src: Source) -> None:
    root = parse("php", src.data)
    _models(src, root)
    if re.search(r"->(add_rules|set_rules|rule)\s*\(", src.text):
        _rules(src, root)
    if "->table(" in src.text and re.search(r"AbstractMigration|Phinx", src.text):
        _phinx(src, root)
    if "Schema::" in src.text:
        _laravel(src, root)
    _routes(src, root)
    _sahana(src, root)
    _page(src, root)
    if ddl.CREATE.search(src.text):
        ddl.embedded(src, root, "php")
