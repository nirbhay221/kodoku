"""Python (2 and 3): Django, SQLAlchemy and web2py models, Alembic steps, and route tables
(Django, Flask, DRF, webapp2, dispatch dicts). App Engine models stay in `facts.python_models`.
"""

from __future__ import annotations

import re

from .base import Source, join, line, parse, text, walk

DJANGO_RELATION = {"ForeignKey", "OneToOneField", "ManyToManyField"}
WEB2PY_ID = "id"


def value(node):
    """A literal, or None when the value is computed."""
    if node is None:
        return None
    t = node.type
    if t == "string":
        if any(c.type == "interpolation" for c in node.named_children):
            return None
        return "".join(text(c) for c in node.named_children if c.type == "string_content")
    if t == "concatenated_string":
        parts = [value(c) for c in node.named_children if c.type != "comment"]
        return "".join(parts) if None not in parts else None
    if t == "integer":
        try:
            return int(text(node).rstrip("lL"), 0)
        except ValueError:
            return None
    if t in ("true", "false"):
        return t == "true"
    if t == "identifier" and text(node) in ("True", "False"):
        return text(node) == "True"
    if t in ("list", "tuple"):
        vals = [value(c) for c in node.named_children if c.type != "comment"]
        return vals if None not in vals else None
    if t == "parenthesized_expression" and node.named_child_count == 1:
        return value(node.named_children[0])
    if t == "call" and text(node.child_by_field_name("function")) in ("_", "T", "gettext", "ugettext"):
        args, _ = arguments(node)
        return value(args[0]) if args else None
    return None


def arguments(call) -> tuple[list, dict]:
    args = call.child_by_field_name("arguments")
    positional, named = [], {}
    if args is None or args.type != "argument_list":
        return positional, named
    for a in args.named_children:
        if a.type == "keyword_argument":
            named[text(a.child_by_field_name("name"))] = a.child_by_field_name("value")
        elif a.type != "comment":
            positional.append(a)
    return positional, named


def called(call) -> str:
    return text(call.child_by_field_name("function")).split(".")[-1]


def assignments(body):
    for st in body.named_children if body is not None else []:
        if st.type == "expression_statement" and st.named_children and st.named_children[0].type == "assignment":
            a = st.named_children[0]
            left, right = a.child_by_field_name("left"), a.child_by_field_name("right")
            if left is not None and right is not None and left.type == "identifier":
                yield text(left), right, line(left), a


# --- models ------------------------------------------------------------------------------------

def _django_field(src: Source, owner: str, name: str, call, at: int) -> dict:
    kind = called(call)
    args, kw = arguments(call)
    null = value(kw.get("null")) is True
    automatic = "default" in kw or "Auto" in kind or kind == "ManyToManyField" or any(
        value(kw.get(k)) is True for k in ("auto_now", "auto_now_add"))
    target = None
    if kind in DJANGO_RELATION:
        node = kw.get("to") or (args[0] if args else None)
        target = value(node) or text(node) if node is not None else None
    length, choices = value(kw.get("max_length")), value(kw.get("choices"))
    flat = [c[0] if isinstance(c, list) and c else c for c in choices] if isinstance(choices, list) else None
    for k in ("unique", "max_length", "min_length"):
        if k in kw and value(kw[k]) not in (None, False):
            src.rule(owner, name, k, at, value(kw[k]))
    return src.column(name, kind, at, not null and not automatic and value(kw.get("blank")) is not True,
                      not_null=not null and kind != "ManyToManyField",
                      default=value(kw.get("default")), choices=flat, references=target,
                      max_length=length if type(length) is int else None,
                      column=value(kw.get("db_column")),
                      primary_key=True if value(kw.get("primary_key")) is True else None)


def _alchemy_column(src: Source, name: str | None, call, at: int, annotation: str = "") -> dict | None:
    args, kw = arguments(call)
    explicit = value(args[0]) if args and args[0].type == "string" else None
    if explicit is not None:
        at = line(args[0])
        args = args[1:]
    name = name or explicit
    if not name:
        return None
    pk = value(kw.get("primary_key")) is True
    nullable = value(kw.get("nullable"))
    if nullable is None and annotation:
        nullable = "Optional" in annotation or "None" in annotation
    not_null = pk or nullable is False
    target = None
    for a in args:
        if a.type == "call" and called(a) == "ForeignKey":
            fargs, _ = arguments(a)
            target = value(fargs[0]) if fargs else None
    type_node = kw.get("type_") or next((a for a in args if not (a.type == "call" and called(a) == "ForeignKey")), None)
    type_ = text(type_node) if type_node is not None else annotation
    size = re.search(r"(?:String|VARCHAR|Unicode)\((?:length=)?(\d+)\)", type_)
    automatic = "default" in kw or "server_default" in kw or (pk and "Integer" in type_)
    return src.column(name, " ".join(type_.split())[:120], at, not_null and not automatic, not_null=not_null,
                      default=value(kw.get("default")), references=target, column=explicit if explicit != name else None,
                      max_length=int(size.group(1)) if size else None, primary_key=True if pk else None)


def _model(src: Source, cls) -> None:
    name = text(cls.child_by_field_name("name"))
    sup = cls.child_by_field_name("superclasses")
    bases = [text(b) for b in sup.named_children if b.type != "keyword_argument"] if sup is not None else []
    body = cls.child_by_field_name("body")
    django, alchemy, table, abstract = [], [], None, False
    for field_name, right, at, node in assignments(body):
        if field_name == "__tablename__":
            table = value(right)
        elif field_name == "__abstract__" and value(right) is True:
            abstract = True
        elif right.type == "call":
            kind = called(right)
            fn = text(right.child_by_field_name("function"))
            if kind in ("Column", "mapped_column"):
                f = _alchemy_column(src, field_name, right, at, text(node.child_by_field_name("type")))
                if f:
                    alchemy.append(f)
            elif (kind.endswith("Field") or kind in DJANGO_RELATION) and not re.match(
                    r"(forms|serializers|fields|filters|wtforms|graphene)\.", fn):
                django.append((field_name, right, at))
    if alchemy or (table and not abstract):
        src.entity(table or name, "sqlalchemy", line(cls), alchemy, class_name=name, bases=bases, abstract=abstract,
                   primary_key=[f["name"] for f in alchemy if f.get("primary_key")])
        return
    for st in body.named_children if body is not None else []:
        if st.type == "class_definition" and text(st.child_by_field_name("name")) == "Meta":
            for key, right, _, _ in assignments(st.child_by_field_name("body")):
                if key == "abstract":
                    abstract = value(right) is True
                elif key == "db_table":
                    table = value(right)
    uses_django = "django" in src.text and re.search(r"\bmodels\b", src.text)
    if not uses_django or any(re.search(r"(Form|Serializer|Filter|FilterSet|Admin|TestCase|Migration)$", b) for b in bases):
        return
    direct = any(b == "models.Model" for b in bases)
    if django and not direct and not any(text(c.child_by_field_name("function")).startswith("models.")
                                         for _, c, _ in django):
        return
    if django or direct or (bases and re.search(r"(^|/)models(\.py$|/)", src.path)):
        fields = [_django_field(src, name, n, c, at) for n, c, at in django]
        src.entity(table or name, "django", line(cls), fields, class_name=name, bases=bases, abstract=abstract,
                   confirmed=bool(direct or django))


def _web2py(src: Source, root) -> None:
    for call in walk(root, "call"):
        if called(call) != "define_table":
            continue
        args, _ = arguments(call)
        at = line(call)
        node = args[0] if args else None
        table = value(node)
        if table is None and node is not None and node.type == "identifier":
            # tablename = "hrm_skill" a few lines up in the same function is the usual Eden form
            scope = call.parent
            while scope is not None and scope.type not in ("function_definition", "module"):
                scope = scope.parent
            before = [a for a in walk(scope, "assignment") if a.start_byte < call.start_byte
                      and text(a.child_by_field_name("left")) == text(node)] if scope is not None else []
            table = value(before[-1].child_by_field_name("right")) if before else None
        if not isinstance(table, str):
            src.unread(at, "define_table with a computed name")
            continue
        fields = [src.column(WEB2PY_ID, "id", at, False, not_null=True, generated=True, implicit=True)]
        for a in args[1:]:
            if a.type == "call" and called(a) == "Field":
                fargs, kw = arguments(a)
                fname = value(fargs[0]) if fargs else None
                if not isinstance(fname, str):
                    src.unread(line(a), f"field of {table} with a computed name")
                    continue
                tnode = fargs[1] if len(fargs) > 1 else kw.get("type")
                requires = text(kw.get("requires"))
                needed = value(kw.get("notnull")) is True or (
                    "IS_NOT_EMPTY" in requires and "IS_EMPTY_OR" not in requires)
                length = value(kw.get("length"))
                fields.append(src.column(fname, str(value(tnode) or text(tnode) or "string")[:120], line(a),
                                         needed and "default" not in kw, not_null=value(kw.get("notnull")) is True,
                                         max_length=length if type(length) is int else None))
                for check in sorted(set(re.findall(r"\bIS_[A-Z0-9_]+", requires))):
                    src.rule(table, fname, check, line(a))
            else:
                src.unread(line(a), f"part of {table} comes from a shared or computed field: {text(a)[:60]}")
        src.entity(table, "web2py", at, fields, primary_key=[WEB2PY_ID])


def _alembic(src: Source, root) -> None:
    for fn in walk(root, "function_definition"):
        if text(fn.child_by_field_name("name")) != "upgrade":
            continue
        batches = {}  # with op.batch_alter_table('t') as batch_op: batch_op.add_column(...) acts on t
        for item in walk(fn, "with_item"):
            m = re.match(r"op\.batch_alter_table\(\s*(.*?)\s*(?:,.*)?\)\s+as\s+(\w+)$", " ".join(text(item).split()))
            if m:
                table = re.fullmatch(r"(['\"])(\w[\w.]*)\1", m.group(1))
                batches[m.group(2)] = table.group(2) if table else None
                if not table:
                    src.unread(line(item), "batch_alter_table with a computed name")
        for call in walk(fn, "call"):
            func = text(call.child_by_field_name("function"))
            owner, _, op = func.partition(".")
            if owner != "op" and owner not in batches:
                continue
            at = line(call)
            args, kw = arguments(call)
            v = [value(a) for a in args]
            if owner in batches:
                if batches[owner] is None:
                    continue
                args, v = [None, *args], [batches[owner], *v]
            if op == "execute":
                if args and re.search(r"(?i)\b(create|alter|drop|rename)\s+table\b", text(args[-1])):
                    src.unread(at, "raw SQL in a migration not applied")
                continue
            if not v or not isinstance(v[0], str):
                if op in ("create_table", "add_column", "drop_column", "alter_column", "drop_table"):
                    src.unread(at, f"{op} with a computed name")
            elif op == "create_table":
                fields = [f for a in args[1:] if a.type == "call" and called(a) == "Column"
                          and (f := _alchemy_column(src, None, a, line(a)))]
                keys = [value(x) for a in args[1:] if a.type == "call" and called(a) == "PrimaryKeyConstraint"
                        for x in arguments(a)[0] if isinstance(value(x), str)]
                src.change("create", v[0], at, fields=fields, primary_key=keys, source_kind="alembic")
            elif op == "add_column":
                f = _alchemy_column(src, None, args[1], line(args[1])) \
                    if len(args) > 1 and args[1].type == "call" and called(args[1]) == "Column" else None
                if f:
                    src.change("add", v[0], f["line"], column=f)
                else:
                    src.unread(at, "add_column with a column built elsewhere")
            elif op == "drop_column" and len(v) > 1 and isinstance(v[1], str):
                src.change("drop", v[0], at, column_name=v[1])
            elif op == "alter_column" and len(v) > 1 and isinstance(v[1], str):
                if "nullable" in kw:
                    src.change("not-null", v[0], at, column_name=v[1], on=value(kw["nullable"]) is False)
                if "type_" in kw:
                    src.change("retype", v[0], at, column_name=v[1], new_type=" ".join(text(kw["type_"]).split()))
                if isinstance(value(kw.get("new_column_name")), str):
                    new = kw["new_column_name"]
                    src.change("rename", v[0], line(new), column_name=v[1], new_name=value(new))
            elif op == "drop_table":
                src.change("drop-table", v[0], at)
            elif op == "rename_table" and len(v) > 1 and isinstance(v[1], str):
                src.change("rename-table", v[0], at, new_name=v[1])


# --- routes ------------------------------------------------------------------------------------

def _routes(src: Source, root) -> None:
    urls_file = re.search(r"(^|/)urls(\.py$|/)", src.path) is not None or "urlpatterns" in src.text
    for node in walk(root, "decorator"):
        inner = node.named_children[0] if node.named_children else None
        if inner is None or inner.type != "call" or "." not in text(inner.child_by_field_name("function")):
            continue
        kind = called(inner)
        if kind not in ("route", "get", "post", "put", "patch", "delete"):
            continue
        args, kw = arguments(inner)
        path = value(args[0]) if args else None
        if not isinstance(path, str) or not path.startswith("/"):
            continue
        methods = value(kw.get("methods")) if kind == "route" else [kind.upper()]
        if kind == "route" and "methods" in kw and not isinstance(methods, list):
            methods = ["ANY"]  # computed: not guessed
        fn = node.parent.child_by_field_name("definition") if node.parent is not None else None
        for m in methods or ["GET"]:
            src.route(str(m).upper(), path, line(node), text(fn.child_by_field_name("name")) if fn is not None else "")

    for call in walk(root, "call"):
        kind = called(call)
        args, _ = arguments(call)
        if not args:
            continue
        path, at = value(args[0]), line(call)
        if kind in ("path", "re_path", "url") and urls_file and len(args) >= 2:
            if not isinstance(path, str):
                src.unread(at, "URL pattern with a computed path")
            elif args[1].type == "call" and called(args[1]) == "include":
                src.unread(at, f"URLs included under /{path.lstrip('^/')}: their prefix is not applied")
            else:
                src.route("ANY", join(re.sub(r"^\^|\$$", "", path)), at, text(args[1])[:100])
        elif kind == "register" and len(args) >= 2 and isinstance(path, str) and (urls_file or "router" in text(call)):
            base = join(re.sub(r"^\^|\$$", "", path))
            src.route("ANY", base, at, text(args[1])[:100], viewset=True)
        elif kind == "add_resource" and len(args) >= 2:
            for a in args[1:]:
                if isinstance(value(a), str):
                    src.route("ANY", value(a), line(a), text(args[0]))
        elif kind in ("Route", "SimpleRoute") and len(args) >= 2:
            if isinstance(path, str):
                src.route("ANY", join(path), at, str(value(args[1]) or text(args[1]))[:100])
            elif args[0].type != "identifier" and "template" not in text(args[0]):
                src.unread(at, "Route with a computed path")
        elif kind.endswith("WSGIApplication") and args[0].type == "list":
            for item in args[0].named_children:
                if item.type != "tuple":
                    continue
                parts = [c for c in item.named_children if c.type != "comment"]
                if len(parts) < 2:
                    continue
                if isinstance(value(parts[0]), str):
                    src.route("ANY", value(parts[0]), line(item), text(parts[1])[:100])
                else:
                    src.unread(line(item), "route tuple with a computed path")

    # Dispatch dicts: HANDLER_CLASSES['api/read'] = 'api.Read', or built from a list of paths.
    for a in walk(root, "assignment"):
        left, right = a.child_by_field_name("left"), a.child_by_field_name("right")
        if left is None or right is None:
            continue
        if left.type == "subscript" and re.search(r"(?i)handler|route|urls", text(left.child_by_field_name("value"))):
            key = value(left.child_by_field_name("subscript"))
            handler = value(right)
            if isinstance(key, str) and isinstance(handler, str) and "." in handler:
                src.route("ANY", join(key), line(a), handler)
        elif left.type == "identifier" and re.search(r"HANDLER|ROUTES", text(left)) and right.type == "call" \
                and called(right) == "dict":
            for clause in walk(right, "for_in_clause"):
                over = clause.child_by_field_name("right")
                for item in over.named_children if over is not None and over.type == "list" else []:
                    if isinstance(value(item), str):
                        src.route("ANY", join(value(item)), line(item))


def _web2py_actions(src: Source, root) -> None:
    """web2py: every public function with no parameters in controllers/<c>.py is the URL /<c>/<function>."""
    m = re.search(r"(?:^|/)controllers/(\w+)\.py$", src.path)
    if not m or not re.search(r"\b(request|response)\.\w|\bs3db\b|\bcurrent\b", src.text):
        return
    for node in root.named_children:
        fn = node.child_by_field_name("definition") if node.type == "decorated_definition" else node
        if fn is None or fn.type != "function_definition":
            continue
        name, params = text(fn.child_by_field_name("name")), fn.child_by_field_name("parameters")
        if name.startswith("_") or (params is not None and params.named_child_count):
            continue
        src.route("ANY", join(m.group(1), "" if name == "index" else name), line(fn), name)


def read(src: Source) -> None:
    root = parse("python", src.data)
    in_migrations = re.search(r"(^|/)(migrations|versions|south_migrations)/", src.path) is not None
    if in_migrations:
        if "op." in src.text:
            _alembic(src, root)
        return  # Django migrations repeat the models, which are read directly
    for cls in walk(root, "class_definition"):
        _model(src, cls)
    if "define_table" in src.text:
        _web2py(src, root)
    if not re.search(r"(^|/)(tests?|unit_tests)/|_test\.py$|(^|/)test_[^/]*\.py$", src.path):
        _routes(src, root)
        _web2py_actions(src, root)
