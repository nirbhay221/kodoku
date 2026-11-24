"""Ruby: Rails schema.rb and migrations, CouchRest and Mongoid properties, validations, routes.rb.

Follows the Rails migration guide: `create_table` adds an `id` key unless `id: false`, columns are
nullable unless `null: false`, `timestamps` is created_at and updated_at, `references :x` is x_id.
"""

from __future__ import annotations

import re

from .base import Source, join, line, parse, text, walk

COLUMN_TYPES = frozenset("""string text integer bigint smallint float decimal numeric datetime timestamp timestamptz
time date binary blob boolean json jsonb uuid inet cidr macaddr hstore citext point polygon geometry geography
st_point interval money xml tsvector mediumtext longtext tinyint serial bigserial float4 float8 enum""".split())
VERBS = ("get", "post", "put", "patch", "delete")
RESTFUL = {"index": ("GET", ""), "create": ("POST", ""), "new": ("GET", "new"), "show": ("GET", ":id"),
           "edit": ("GET", ":id/edit"), "update": ("PUT", ":id"), "destroy": ("DELETE", ":id")}
SINGULAR = {"create": ("POST", ""), "new": ("GET", "new"), "show": ("GET", ""), "edit": ("GET", "edit"),
            "update": ("PUT", ""), "destroy": ("DELETE", "")}


def singular(word: str) -> str:
    """Enough of ActiveSupport's inflector for resource names."""
    for tail, to in (("ies", "y"), ("sses", "ss"), ("uses", "us"), ("xes", "x"), ("ches", "ch"), ("shes", "sh"),
                     ("s", "")):
        if word.endswith(tail) and len(word) > len(tail):
            return word[:-len(tail)] + to
    return word


def value(node):
    """A literal, or None when the value is computed."""
    if node is None:
        return None
    t = node.type
    if t in ("string", "delimited_symbol", "bare_string", "bare_symbol"):
        if any(c.type == "interpolation" for c in node.named_children):
            return None
        return "".join(text(c) for c in node.named_children if c.type in ("string_content", "escape_sequence"))
    if t == "simple_symbol":
        return text(node)[1:]
    if t == "hash_key_symbol":
        return text(node)
    if t == "integer":
        try:
            return int(text(node).replace("_", ""), 0)
        except ValueError:
            return None
    if t in ("true", "false"):
        return t == "true"
    if t in ("array", "string_array", "symbol_array"):
        items = [value(c) for c in node.named_children]
        return items if None not in items else None
    return None


def arguments(call) -> tuple[list, dict]:
    """(positional nodes, {option: node})"""
    args = call.child_by_field_name("arguments")
    positional, options = [], {}
    for a in args.named_children if args is not None else []:
        pairs = [a] if a.type == "pair" else [c for c in a.named_children if c.type == "pair"] if a.type == "hash" else []
        for p in pairs:
            key = value(p.child_by_field_name("key"))
            if isinstance(key, str):
                options[key] = p.child_by_field_name("value")
        if not pairs and a.type != "block_argument":
            positional.append(a)
    return positional, options


def method(call) -> str:
    return text(call.child_by_field_name("method"))


def block_statements(call) -> list:
    block = call.child_by_field_name("block")
    body = block.child_by_field_name("body") if block is not None else None
    return list(body.named_children) if body is not None else []


def names(nodes) -> list[str]:
    out = []
    for n in nodes:
        v = value(n)
        out += [x for x in (v if isinstance(v, list) else [v]) if isinstance(x, str)]
    return out


def _column(src: Source, name: str, type_: str, at: int, options: dict) -> dict:
    not_null = value(options.get("null")) is False
    default = options.get("default")
    has_default = default is not None and text(default) != "nil"
    limit = value(options.get("limit"))
    return src.column(name, type_, at, not_null and not has_default, not_null=not_null,
                      default=value(default) if has_default else None,
                      max_length=limit if type(limit) is int and type_ in ("string", "varchar") else None)


def _create_table(src: Source, call, is_schema: bool) -> None:
    positional, options = arguments(call)
    table = value(positional[0]) if positional else None
    if not isinstance(table, str):
        src.unread(line(call), "create_table with a computed name")
        return
    at, fields, key = line(call), [], []
    if value(options.get("id")) is not False:
        pk = value(options.get("primary_key")) or "id"
        key = pk if isinstance(pk, list) else [pk]
        if len(key) == 1:
            kind = value(options.get("id"))
            fields.append(src.column(key[0], kind if isinstance(kind, str) else "integer", at, False,
                                     not_null=True, generated=True, implicit=True))
    for st in block_statements(call):
        if st.type != "call" or st.child_by_field_name("receiver") is None:
            continue
        kind, here = method(st), line(st)
        args, opts = arguments(st)
        if kind in ("references", "belongs_to"):
            for n in names(args):
                fields.append({**_column(src, f"{n}_id", "integer", here, opts), "references": n})
        elif kind == "timestamps":
            fields += [_column(src, n, "datetime", here, opts) for n in ("created_at", "updated_at")]
        elif kind == "column" and len(args) >= 2 and isinstance(value(args[0]), str):
            fields.append(_column(src, value(args[0]), str(value(args[1]) or text(args[1])), here, opts))
        elif kind in COLUMN_TYPES:
            got = names(args)
            fields += [_column(src, n, kind, here, opts) for n in got]
            if not got:
                src.unread(here, f"column of {table} with a computed name")
        elif kind not in ("index", "foreign_key", "check_constraint", "unique_constraint", "exclusion_constraint"):
            src.unread(here, f"{kind} in {table} not understood")
    if is_schema:
        src.entity(table, "rails-schema", at, fields, primary_key=key)
    else:
        src.change("create", table, at, fields=fields, primary_key=key, source_kind="rails-migration")


def _migration_step(src: Source, call) -> None:
    kind = method(call)
    args, opts = arguments(call)
    v = [value(a) for a in args]
    at = line(call)
    known = v and isinstance(v[0], str) and (len(v) < 2 or isinstance(v[1], str))
    if not known:
        src.unread(at, f"{kind} with a computed name")
    elif kind in ("add_column", "change_column") and len(v) >= 3:
        src.change("add" if kind == "add_column" else "modify", v[0], at,
                   column=_column(src, v[1], str(v[2] or text(args[2])), at, opts))
    elif kind in ("add_reference", "add_belongs_to") and len(v) >= 2:
        src.change("add", v[0], at, column=_column(src, f"{v[1]}_id", "integer", at, opts))
    elif kind == "add_timestamps":
        for n in ("created_at", "updated_at"):
            src.change("add", v[0], at, column=_column(src, n, "datetime", at, opts))
    elif kind == "remove_column" and len(v) >= 2:
        src.change("drop", v[0], at, column_name=v[1])
    elif kind == "remove_columns" and len(v) >= 2:
        for n in v[1:]:
            if isinstance(n, str):
                src.change("drop", v[0], at, column_name=n)
            else:
                src.unread(at, "remove_columns with a computed name")
    elif kind in ("remove_reference", "remove_belongs_to") and len(v) >= 2:
        src.change("drop", v[0], at, column_name=f"{v[1]}_id")
    elif kind == "remove_timestamps":
        for n in ("created_at", "updated_at"):
            src.change("drop", v[0], at, column_name=n)
    elif kind == "rename_column" and len(v) >= 3:
        src.change("rename", v[0], at, column_name=v[1], new_name=v[2])
    elif kind == "rename_table" and len(v) >= 2:
        src.change("rename-table", v[0], at, new_name=v[1])
    elif kind == "drop_table":
        src.change("drop-table", v[0], at)
    elif kind == "change_column_default" and len(v) >= 2:
        node = opts["to"] if "to" in opts else args[2] if len(args) > 2 else None
        given = value(node)
        if node is None or (given is None and text(node) != "nil"):
            src.unread(at, "change_column_default with a computed value")
        else:
            src.change("default", v[0], at, column_name=v[1], default=given)
    elif kind == "change_column_null" and len(v) >= 3:
        src.change("not-null", v[0], at, column_name=v[1], on=v[2] is False)
    else:
        src.unread(at, f"{kind} not understood")


MIGRATION_STEPS = {"add_column", "change_column", "add_reference", "add_belongs_to", "add_timestamps",
                   "remove_column", "remove_columns", "remove_reference", "remove_belongs_to", "remove_timestamps",
                   "rename_column", "rename_table", "drop_table", "change_column_null", "change_column_default"}
# Rails steps that change tables in ways not replayed here (schema_statements.rb): said, never dropped.
NOT_REPLAYED = {"create_join_table", "drop_join_table", "add_columns"}


def _change_table(src: Source, call) -> None:
    positional, _ = arguments(call)
    table = value(positional[0]) if positional else None
    if not isinstance(table, str):
        src.unread(line(call), "change_table with a computed name")
        return
    for st in block_statements(call):
        if st.type != "call":
            continue
        kind, at = method(st), line(st)
        args, opts = arguments(st)
        got = names(args)
        if kind in ("remove", "remove_references", "remove_belongs_to", "remove_timestamps"):
            if kind == "remove_timestamps":
                got = ["created_at", "updated_at"]
            elif kind != "remove":
                got = [f"{n}_id" for n in got]
            for n in got:
                src.change("drop", table, at, column_name=n)
        elif kind == "rename" and len(got) >= 2:
            src.change("rename", table, at, column_name=got[0], new_name=got[1])
        elif kind == "change" and len(got) >= 2:
            src.change("modify", table, at, column=_column(src, got[0], got[1], at, opts))
        elif kind == "timestamps":
            for n in ("created_at", "updated_at"):
                src.change("add", table, at, column=_column(src, n, "datetime", at, opts))
        elif kind in ("references", "belongs_to"):
            for n in got:
                src.change("add", table, at, column=_column(src, f"{n}_id", "integer", at, opts))
        elif kind == "column" and len(got) >= 2:
            src.change("add", table, at, column=_column(src, got[0], got[1], at, opts))
        elif kind in COLUMN_TYPES and got:
            for n in got:
                src.change("add", table, at, column=_column(src, n, kind, at, opts))
        elif kind not in ("index", "remove_index", "foreign_key"):
            src.unread(at, f"{kind} in change_table of {table} not understood")


def _migration(src: Source, root) -> None:
    def visit(node):
        if node.type in ("method", "singleton_method") and text(node.child_by_field_name("name")) == "down":
            return  # the way back is not the schema
        if node.type == "call":
            name = method(node)
            if name == "create_table":
                _create_table(src, node, False)
                return
            if name in MIGRATION_STEPS and node.child_by_field_name("receiver") is None:
                _migration_step(src, node)
                return
            if name == "change_table":
                _change_table(src, node)
                return
            if name == "reversible":
                src.unread(line(node), "reversible block not applied")
                return
            if name in NOT_REPLAYED and node.child_by_field_name("receiver") is None:
                src.unread(line(node), f"{name} not applied")
                return
            if name == "execute" and re.search(r"(?i)\b(create|alter|drop|rename)\s+table\b", text(node)):
                src.unread(line(node), "raw SQL in a migration not applied")
                return
        for c in node.named_children:
            visit(c)
    visit(root)


def _model(src: Source, cls) -> None:
    name = text(cls.child_by_field_name("name"))
    body = cls.child_by_field_name("body")
    fields, document = [], False
    for st in body.named_children if body is not None else []:
        if st.type != "call" or st.child_by_field_name("receiver") is not None:
            continue
        kind, at = method(st), line(st)
        args, opts = arguments(st)
        if kind in ("property", "field") and args and isinstance(value(args[0]), str):
            document = True
            type_ = text(opts["type"]) if "type" in opts else text(args[1]) if len(args) > 1 else "any"
            fields.append(src.column(value(args[0]), type_, at,
                                     default=value(opts.get("default")) if "default" in opts else None))
        elif kind == "timestamps!":
            fields += [src.column(n, "datetime", at) for n in ("created_at", "updated_at")]
        elif kind.startswith("validates_") and kind not in ("validates_each", "validates_with"):
            for n in names(args):
                src.rule(name, n, kind[len("validates_"):], at,
                         {k: text(o)[:120] for k, o in opts.items() if k != "message"} or None)
        elif kind == "validates":
            for n in names(args):
                for k, o in opts.items():
                    if k not in ("message", "if", "unless", "on", "allow_nil", "allow_blank"):
                        src.rule(name, n, k, at, text(o)[:120])
    if document:
        src.entity(name, "document-model", line(cls), fields)


def _routes(src: Source, root) -> None:
    def visit(statements, prefix: str, member: str, collection: str) -> None:
        for st in statements:
            if st.type in ("if", "unless", "then", "else", "body_statement", "block_body"):
                visit(st.named_children, prefix, member, collection)
                continue
            if st.type != "call":
                continue
            kind, at = method(st), line(st)
            args, opts = arguments(st)
            inner = block_statements(st)
            first = value(args[0]) if args else None
            if kind in ("resources", "resource"):
                plural = kind == "resources"
                table = RESTFUL if plural else SINGULAR
                only, skip = value(opts.get("only")), value(opts.get("except"))
                only = [only] if isinstance(only, str) else only
                skip = [skip] if isinstance(skip, str) else skip or []
                for n in names(args):
                    p = value(opts.get("path"))
                    base = join(prefix, p if isinstance(p, str) else n)
                    for action, (verb, tail) in table.items():
                        if (only is None or action in only) and action not in skip:
                            src.route(verb, join(base, tail), at, f"{n}#{action}")
                    one = join(base, ":id") if plural else base
                    nested = join(base, f":{singular(n)}_id") if plural else base
                    visit(inner, nested, one, base)
            elif kind == "namespace" and isinstance(first, str):
                p = value(opts.get("path"))
                base = join(prefix, p if isinstance(p, str) else first)
                visit(inner, base, base, base)
            elif kind == "scope":
                p = value(opts.get("path")) if "path" in opts else first if args and args[0].type == "string" else ""
                base = join(prefix, p) if isinstance(p, str) else prefix
                visit(inner, base, base, base)
            elif kind == "member":
                visit(inner, member, member, collection)
            elif kind == "collection":
                visit(inner, collection, member, collection)
            elif kind in VERBS or kind == "match":
                base = member if value(opts.get("on")) == "member" else collection \
                    if value(opts.get("on")) == "collection" else prefix
                path, target = first, value(opts.get("to"))
                if path is None:
                    # get "path" => "controller#action"
                    a = st.child_by_field_name("arguments")
                    pair = next((c for c in a.named_children if c.type == "pair"), None) if a is not None else None
                    if pair is not None and pair.child_by_field_name("key").type == "string":
                        path, target = value(pair.child_by_field_name("key")), value(pair.child_by_field_name("value"))
                if isinstance(path, str):
                    via = value(opts.get("via"))
                    for verb in (via if isinstance(via, list) else [via or kind]) if kind == "match" else [kind]:
                        src.route("ANY" if verb in ("match", "all") else str(verb).upper(), join(base, path), at,
                                  target if isinstance(target, str) else "")
                else:
                    src.unread(at, f"{kind} route with a computed path")
            elif kind == "connect" and isinstance(first, str):  # Rails 2
                src.route("ANY", join(prefix, first), at)
            elif kind == "root":
                src.route("GET", join(prefix), at, first if isinstance(first, str) else "")
            elif kind in ("mount", "devise_for", "use_doorkeeper", "draw") and not inner:
                src.unread(at, f"{kind} adds routes from another file or gem")
            else:
                visit(inner, prefix, member, collection)
    visit(root.named_children, "", "", "")


def read(src: Source) -> None:
    root = parse("ruby", src.data)
    p = "/" + src.path
    if p.endswith("schema.rb"):
        for call in walk(root, "call"):
            if method(call) == "create_table":
                _create_table(src, call, True)
    elif re.search(r"/db/migrate/[^/]+\.rb$", p):
        _migration(src, root)
    elif re.search(r"/config/routes(/.+)?\.rb$|/config/routes\.rb$", p):
        _routes(src, root)
    elif "/models/" in p and not re.search(r"/(spec|test)/", p):
        for cls in walk(root, "class"):
            _model(src, cls)
