"""Facts Drain can read from code without a model (pre-AI requirements B1 to B3, B5).

Each fact is cited: `file`, `line` and `quote`, the exact text of that line, so the same verifier that
checks the assessor's claims can check these. Nothing here runs organ code or follows its imports.

- entities: SQL `CREATE TABLE` and same-file `ALTER TABLE` (MySQL, Postgres), App Engine `db`/`ndb` model classes
  (tree-sitter, so Python 2 files parse too), JPA `@Entity` classes.
- interfaces: App Engine `app.yaml` handlers, `cron.yaml` jobs, `queue.yaml` queues, Android manifest
  permissions and components, Kohana 2 controllers (Ushahidi v2, SwiftRiver), Spring and JAX-RS routes.
- old_tests: the organ's own test functions, which encode behavior someone once cared about.
- history: commit, contributor and churn counts from git. Contributors are counted, never named.

Every extractor is defensive: a file it cannot read is skipped with a reason, never fatal.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import PurePosixPath

import tree_sitter as ts
import yaml

from .index import _language, is_vendored
from .readers import dotnet, jvm, php, python, ruby, schema, xmlmap
from .readers.base import Source

MAX_FACT_FILE = 8_000_000  # SQL dumps are often bigger than source files
MAX_PER_KIND = 20000
NOT_READ = (
    "JavaScript and TypeScript models and routes",
    "any language other than Python, Java, Groovy, PHP, Ruby, C#, SQL and the XML and YAML formats named in facts",
    "routes or models added by gems, packages and plugins that are not in the repository",
    "URL prefixes of included route files", "fields built by helpers or loops (reported where seen)",
    "stored procedures, triggers and views", "behavior that only exists at run time",
)


@dataclass
class Facts:
    entities: list[dict] = field(default_factory=list)
    interfaces: list[dict] = field(default_factory=list)
    old_tests: list[dict] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)
    rules: list[dict] = field(default_factory=list)
    data_model: list[dict] = field(default_factory=list)
    changes: list[dict] = field(default_factory=list)  # working lists, not written to the dossier
    classes: list[dict] = field(default_factory=list)

    def as_dict(self) -> dict:
        for kind, items in (("entities", self.entities), ("interfaces", self.interfaces),
                            ("old_tests", self.old_tests), ("rules", self.rules), ("data_model", self.data_model)):
            if len(items) > MAX_PER_KIND:
                self.skipped.append({"file": "", "reason": f"{len(items) - MAX_PER_KIND} {kind} over the limit"})
        return {"not_read": list(NOT_READ), "rules": self.rules[:MAX_PER_KIND],
                "data_model": self.data_model[:MAX_PER_KIND], "entities": self.entities[:MAX_PER_KIND], "interfaces": self.interfaces[:MAX_PER_KIND],
                "old_tests": self.old_tests[:MAX_PER_KIND], "skipped": self.skipped[:MAX_PER_KIND]}


def kind_of(path: str) -> str | None:
    """Which extractor reads this file, or None. Decided from the path alone, before reading."""
    if is_vendored(path):
        return None
    name = PurePosixPath(path).name.lower()
    if name.endswith(".sql"):
        return "sql"
    if name in ("app.yaml", "cron.yaml", "queue.yaml"):
        return "appengine"
    if name == "androidmanifest.xml":
        return "android"
    for ext, k in ((".py", "python"), (".java", "java"), (".php", "php"), (".inc", "php"), (".js", "javascript"),
                   (".rb", "ruby"), (".cs", "csharp"), (".groovy", "groovy"), (".xml", "xml")):
        if name.endswith(ext):
            return k
    return None


def _line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def _quote(lines: list[str], line: int) -> str:
    return lines[line - 1].strip()[:300] if 0 < line <= len(lines) else ""


def _cite(lines: list[str], path: str, line: int) -> dict:
    return {"file": path, "line": line, "quote": _quote(lines, line)}


def extract(path: str, data: bytes, facts: Facts) -> None:
    kind = kind_of(path)
    if kind is None:
        return
    if len(data) > MAX_FACT_FILE:
        facts.skipped.append({"file": path, "reason": "too-large"})
        return
    if kind == "php" and path.lower().endswith(".inc") and b"<?" not in data:
        return  # .inc is also used by C, assembler and others
    src = Source(path, data)
    text = src.text
    before = len(facts.entities)
    try:
        if kind == "sql":
            if _ROLLBACK.search(path):
                facts.skipped.append({"file": path, "reason": "rollback script, not replayed"})
                return
            if down := _DOWN_HALF.search(text):
                text = text[:down.start()]
            facts.entities += sql_entities(path, text, facts.skipped, facts.changes)
        elif kind == "appengine":
            facts.interfaces += appengine_interfaces(path, text)
        elif kind == "android":
            facts.interfaces += android_interfaces(path, text)
        elif kind == "python":
            python.read(src)
            # db.Model is also Flask-SQLAlchemy's base, so a class two readers claim goes to the surer one: a
            # confirmed reading beats a guess (a ndb.Model class in a models.py that also imports Django).
            sure = {e["line"] for e in src.found.entities if e.get("confirmed", True)}
            ae = [e for e in python_models(path, data) if e["line"] not in sure]
            taken = {e["line"] for e in ae}
            src.found.entities[:] = [e for e in src.found.entities if e["line"] not in taken]
            facts.entities += ae
        elif kind == "java":
            jvm.java(src)
            facts.interfaces += java_facts(path, data)[1]
        elif kind == "groovy":
            jvm.groovy(src)
        elif kind == "php":
            php.read(src)
            facts.interfaces += kohana_routes(path, data)
        elif kind == "ruby":
            ruby.read(src)
        elif kind == "csharp":
            dotnet.read(src)
        elif kind == "xml":
            xmlmap.read(src)
        found = src.found
        for c in found.changes:
            if c["op"] == "sql":  # SQL inside a program string, padded to the file's own lines
                for t in sql_entities(path, c["sql"], facts.skipped, facts.changes, in_code=True):
                    facts.entities.append({**t, **src.cite(t["line"]), "source": "sql-in-code"})
        facts.entities += found.entities
        facts.interfaces += found.interfaces
        facts.rules += found.rules
        facts.classes += found.classes
        facts.changes += [c for c in found.changes if c["op"] != "sql"]
        facts.skipped += found.unread
        if is_test_file(path):
            for e in facts.entities[before:]:
                e["in_test_file"] = True  # a fixture model such as PersonForTest, not the real data model
            t = old_tests(path, text, kind)
            if t["tests"]:
                facts.old_tests.append(t)
    except Exception as e:  # noqa: BLE001 - one odd file must not sink the organ
        facts.skipped.append({"file": path, "reason": f"extractor failed: {type(e).__name__}"})


def _apply_alter(table: dict, step: dict) -> bool:
    """One ALTER action saved by `sql_entities`, padded so its lines are the file's lines."""
    text = step["sql"]
    code = _sql_code(text, step["postgres"])
    ok = True
    for a, b in _parts(code, 0, len(text)):
        ok = _alter(step["file"], text, code, a, b, table) and ok
    keys = {k.lower() for k in table.get("primary_key") or []}
    for f in table["fields"]:
        if "not_null" in f:
            if f["name"].lower() in keys:
                f["not_null"] = True
            f["required"] = f["not_null"] and "default" not in f and not f.get("generated")
    return ok


def finish(facts: Facts) -> None:
    """Link what spans files. Call once, after every file of the organ went through `extract`."""
    facts.entities = schema.link(resolve_inheritance(facts.entities), facts.classes)
    real = [e for e in facts.entities if not e.get("in_test_file") and not is_test_file(e["file"])]
    steps = [c for c in facts.changes if not is_test_file(c["file"])]
    facts.data_model, unread = schema.resolve(real, steps, _apply_alter)
    facts.skipped += unread


# --- B1 entities: SQL ------------------------------------------------------------------------
# Positions are never searched for: `_sql_code` returns text of the same length in which comments and
# COPY data are blank and the inside of every quote is masked, so an offset there is an offset in the file.

_NAME = r"(?:`[^`]*`|\"[^\"]*\"|\[[^\]]*\]|[\w$]+)"
_QNAME = rf"{_NAME}(?:\s*\.\s*{_NAME})*"
_CREATE = re.compile(rf"\bCREATE\s+(?:(?:GLOBAL|LOCAL|TEMPORARY|TEMP|UNLOGGED)\s+)*TABLE\s+"
                     rf"(?:IF\s+NOT\s+EXISTS\s+)?({_QNAME})", re.I)
_ALTER = re.compile(rf"\bALTER\s+(?:IGNORE\s+)?TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?({_QNAME})", re.I)
_DROP = re.compile(rf"\bDROP\s+TABLE\s+(IF\s+EXISTS\s+)?({_QNAME}(?:\s*,\s*{_QNAME})*)", re.I)
_RENAME = re.compile(rf"\bRENAME\s+TABLE\s+({_QNAME})\s+TO\s+({_QNAME})", re.I)
# the undo side of a migration tool: never part of the history that led to the current schema
_ROLLBACK = re.compile(r"(^|[./_-])down\.sql$|(^|/)(rollbacks?|downgrades?|uninstall)(/|[^/]*\.sql$)", re.I)
_DOWN_HALF = re.compile(r"^[ \t]*--[ \t]*(\+goose[ \t]+Down|\+migrate[ \t]+Down|migrate:down)\b", re.I | re.M)
_POSTGRES = re.compile(r"search_path|::|\b(?:big)?serial\b|character varying|with(?:out)? time zone|pg_catalog", re.I)
_MYSQL = re.compile(r"^[ \t]*\)[^;'\n]*\bENGINE[ \t]*=|^[ \t]*CREATE[ \t]+TABLE[ \t]+(?:IF[ \t]+NOT[ \t]+EXISTS[ \t]+)?`|"
                    r"^[ \t]*-- MySQL dump|^[ \t]*/\*!\d{5}[ \t]", re.I | re.M)
_COLUMN_END = re.compile(r"\s(?:NOT\s+NULL|NULL|DEFAULT|PRIMARY|UNIQUE|REFERENCES|AUTO_?INCREMENT|COMMENT|COLLATE|"
                         r"CHECK|CONSTRAINT|GENERATED|ON\s+UPDATE|CHARACTER\s+SET|CHARSET|AFTER|FIRST)\b", re.I)


def is_postgres(text: str) -> bool:
    """A MySQL dump may hold `::` or a Postgres word inside its data. What only MySQL writes outside its data
    (a table engine, a name in backticks at the start of a definition) settles it."""
    return bool(_POSTGRES.search(text)) and not _MYSQL.search(text)


def _sql_code(text: str, postgres: bool) -> str:
    out = list(text)
    i, n = 0, len(text)

    def blank(a: int, b: int, char: str = " ") -> None:
        for j in range(a, b):
            if text[j] != "\n":
                out[j] = char

    versioned = False
    while i < n:
        c = text[i]
        two = text[i:i + 2]
        if (two == "--" and (postgres or i + 2 == n or text[i + 2].isspace() or text[i + 2] == "-")
                or c == "#" and not postgres):
            end = text.find("\n", i)
            end = n if end < 0 else end
            blank(i, end)
        elif two == "/*" and not postgres and text[i + 2:i + 3] == "!":
            end = i + 3  # MySQL runs what is inside /*!50001 ... */
            while end < n and text[end].isdigit():
                end += 1
            blank(i, end)
            versioned = True
        elif two == "*/" and versioned:
            end = i + 2
            blank(i, end)
            versioned = False
        elif two == "/*":
            end = text.find("*/", i + 2)
            end = n if end < 0 else end + 2
            blank(i, end)
        elif c in "'\"`":
            end = i + 1
            escapes = not postgres and c != "`"
            while end < n:
                if escapes and text[end] == "\\":
                    end += 2
                elif text[end] == c:
                    if text[end + 1:end + 2] != c:
                        break
                    end += 2
                else:
                    end += 1
            end = min(end, n)
            blank(i + 1, end, "x")
            end += 1
        elif c == "$" and postgres and (tag := re.compile(r"\$(?:[A-Za-z_]\w*)?\$").match(text, i)):
            end = text.find(tag.group(), tag.end())
            end = n if end < 0 else end + len(tag.group())
            blank(i, end)
        elif two == "$$" and not postgres:  # the statement end after DELIMITER $$
            out[i], out[i + 1] = ";", " "
            end = i + 2
        elif postgres and c in "Cc" and (i == 0 or text[i - 1] == "\n") and (
                copy := re.compile(r"COPY\s[^;]+FROM\s+stdin;", re.I).match(text, i)):
            stop = re.compile(r"^\\\.\r?$", re.M).search(text, copy.end())
            end = stop.end() if stop else n
            blank(i, end)
        else:
            end = i + 1
        i = end
    return "".join(out)


def _unquote(name: str) -> str:
    last = re.findall(_NAME, name)[-1]
    return last[1:-1] if last[0] in "`\"[" else last


def _parts(code: str, start: int, end: int) -> list[tuple[int, int]]:
    """Spans between the commas that are outside parentheses, without surrounding whitespace."""
    spans, depth, a = [], 0, start
    for i in range(start, end + 1):
        c = code[i] if i < end else ","
        depth += (c == "(") - (c == ")")
        if c == "," and (depth <= 0 or i == end):
            x, y = a, i
            while x < y and code[x].isspace():
                x += 1
            while y > x and code[y - 1].isspace():
                y -= 1
            if x < y:
                spans.append((x, y))
            a = i + 1
    return spans


def _key_columns(text: str, code: str, start: int, end: int) -> list[str]:
    a = code.find("(", start, end)
    b = code.rfind(")", start, end)
    names = []
    for x, y in _parts(code, a + 1, b) if 0 <= a < b else []:
        if m := re.match(_NAME, text[x:y]):
            names.append(_unquote(m.group()))
    return names


def _is_constraint(code: str, postgres: bool) -> bool:
    if re.match(r"(PRIMARY\s+KEY|FOREIGN\s+KEY)\b|CONSTRAINT\s|CHECK\s*\(|EXCLUDE\s+(USING\b|\()|LIKE\s", code, re.I):
        return True
    if re.match(r"UNIQUE(\s+(KEY|INDEX)\b|\s*\()", code, re.I):
        return True
    return not postgres and bool(re.match(
        rf"(KEY|INDEX|FULLTEXT|SPATIAL|UNIQUE)\b(\s+(KEY|INDEX)\b)?(\s*{_NAME})?(\s+USING\s+\w+)?\s*\(", code, re.I))


def _column(path: str, text: str, code: str, start: int, end: int) -> dict | None:
    m = re.match(_NAME, text[start:end])
    if not m:
        return None
    a = start + m.end()
    stop = _COLUMN_END.search(code, a, end)
    ctype = " ".join(text[a:stop.start() if stop else end].split())
    rest = code[a:end]
    f = {"name": _unquote(m.group()), "type": ctype, "file": path, "line": _line_of(text, start),
         "not_null": bool(re.search(r"\bNOT\s+NULL\b|\bPRIMARY\s+KEY\b|^\s*(small|big)?serial\b", rest, re.I)),
         "generated": bool(re.search(r"\bAUTO_?INCREMENT\b|\bGENERATED\b|^\s*(small|big)?serial\b", rest, re.I))}
    if d := re.compile(r"\bDEFAULT\s+", re.I).search(code, a, end):
        next_clause = _COLUMN_END.search(code, d.end(), end)
        value = text[d.end():next_clause.start() if next_clause else end].strip()
        if value and value.upper() != "NULL":
            f["default"] = value.strip("'")
    if re.match(r"ENUM\s*\(", ctype, re.I):
        f["choices"] = [v.replace("''", "'") for v in re.findall(r"'((?:[^']|'')*)'", ctype)]
    if size := re.match(r"(?:N?(?:VAR)?CHAR|CHARACTER(?:\s+VARYING)?)\s*\(\s*(\d+)\s*\)", ctype, re.I):
        f["max_length"] = int(size.group(1))
    if re.search(r"\bPRIMARY\s+KEY\b", rest, re.I):
        f["primary_key"] = True
    return f


def _alter(path: str, text: str, code: str, start: int, end: int, table: dict) -> bool:
    """Apply one ALTER action. False means it changes columns in a way this reader does not know."""
    body = code[start:end]
    fields = table["fields"]

    def index(name: str) -> int | None:
        return next((i for i, f in enumerate(fields) if f["name"].lower() == name.lower()), None)

    def name_at(m: re.Match, group: int) -> str:
        return _unquote(text[start + m.start(group):start + m.end(group)])

    if re.match(r"ADD\s+(CONSTRAINT\s+\S+\s+)?PRIMARY\s+KEY\b", body, re.I):
        table["primary_key"] = _key_columns(text, code, start, end)
        return True
    if m := re.match(r"ADD\s+(?:COLUMN\s+)?(?:IF\s+NOT\s+EXISTS\s+)?", body, re.I):
        a = start + m.end()
        if _is_constraint(code[a:end], False):
            return True
        spans = [(a, end)]
        if code[a:a + 1] == "(":
            spans = _parts(code, a + 1, code.rfind(")", a, end))
        for x, y in spans:
            f = _column(path, text, code, x, y)
            if f is None:
                return False
            if index(f["name"]) is None:
                fields.append(f)
        return True
    if re.match(r"DROP\s+PRIMARY\s+KEY", body, re.I):
        table["primary_key"] = []
        return True
    if re.match(r"DROP\s+(INDEX|KEY|CONSTRAINT|FOREIGN)\b", body, re.I):
        return True
    if m := re.match(rf"DROP\s+(?:COLUMN\s+)?(?:IF\s+EXISTS\s+)?({_NAME})", body, re.I):
        i = index(name_at(m, 1))
        if i is None:
            return False
        fields.pop(i)
        return True
    if m := re.match(rf"CHANGE\s+(?:COLUMN\s+)?({_NAME})\s+(?={_NAME})|MODIFY\s+(?:COLUMN\s+)?(?={_NAME})", body, re.I):
        new = _column(path, text, code, start + m.end(), end)
        if new is None:
            return False
        i = index(name_at(m, 1) if m.group(1) else new["name"])
        if i is None:
            return False
        fields[i] = new
        return True
    if re.match(r"RENAME\s+(CONSTRAINT|INDEX|KEY)\b", body, re.I):
        return True
    if m := re.match(rf"RENAME\s+(?:COLUMN\s+)?({_NAME})\s+TO\s+({_NAME})", body, re.I):
        i = index(name_at(m, 1))
        if i is None:
            return False
        fields[i] = {**fields[i], "name": name_at(m, 2), "file": path, "line": _line_of(text, start + m.start(2))}
        return True
    if m := re.match(rf"ALTER\s+(?:COLUMN\s+)?({_NAME})\s+(?:SET\s+DATA\s+)?TYPE\s+", body, re.I):
        i = index(name_at(m, 1))
        if i is None:
            return False
        using = re.search(r"\s(USING|COLLATE)\b", body[m.end():], re.I)
        stop = start + m.end() + using.start() if using else end
        fields[i] = {**fields[i], "type": " ".join(text[start + m.end():stop].split())}
        return True
    if m := re.match(rf"ALTER\s+(?:COLUMN\s+)?({_NAME})\s+(SET|DROP)\s+(NOT\s+NULL|DEFAULT)", body, re.I):
        i = index(name_at(m, 1))
        if i is None:
            return False
        on = m.group(2).upper() == "SET"
        if m.group(3).upper() != "DEFAULT":
            fields[i]["not_null"] = on
        elif on:
            fields[i]["default"] = text[start + m.end():end].strip().strip("'")
        else:
            fields[i].pop("default", None)
        return True
    return bool(re.match(r"(OWNER\s+TO|ENGINE|AUTO_INCREMENT|DISABLE|ENABLE|COMMENT|CLUSTER)\b", body, re.I))


def sql_entities(path: str, text: str, skipped: list[dict] | None = None,
                 changes: list[dict] | None = None, in_code: bool = False) -> list[dict]:
    """Tables as this one file leaves them. Anything unread is added to `skipped`, never dropped quietly."""
    skipped = skipped if skipped is not None else []
    postgres = is_postgres(text)
    code = _sql_code(text, postgres)
    lines = text.split("\n")

    def skip(pos: int, reason: str) -> None:
        skipped.append({"file": path, "line": _line_of(text, pos), "reason": reason})

    events = sorted([(m.start(), "create", m) for m in _CREATE.finditer(code)]
                    + [(m.start(), "alter", m) for m in _ALTER.finditer(code)]
                    + [(m.start(), "rename", m) for m in _RENAME.finditer(code)]
                    # in program code a DROP is usually the uninstall path, so it is not replayed there
                    + ([] if in_code else [(m.start(), "drop", m) for m in _DROP.finditer(code)]),
                    key=lambda e: e[0])
    out: list[dict] = []
    latest: dict[str, dict] = {}

    def rename(old: str, new: str, at: int) -> None:
        if (table := latest.pop(old.lower(), None)) is not None:
            table["name"] = new
            table["as_of"] = _line_of(text, at)  # it carries this name from here on
            latest[new.lower()] = table
        elif changes is not None:
            changes.append({"op": "rename-table", "table": old, "new_name": new,
                            **_cite(lines, path, _line_of(text, at))})
        else:
            skip(at, f"rename of {old} not applied: the table is created in another file")

    for n, (pos, what, m) in enumerate(events):
        limit = events[n + 1][0] if n + 1 < len(events) else len(text)
        if what == "drop":
            for one in re.finditer(_QNAME, text[m.start(2):m.end(2)]):
                at = m.start(2) + one.start()
                name = _unquote(one.group())
                if (table := latest.pop(name.lower(), None)) is not None:
                    out = [t for t in out if t is not table]
                if changes is not None:
                    changes.append({"op": "drop-table", "table": name, "if_exists": bool(m.group(1)),
                                    **_cite(lines, path, _line_of(text, at))})
            continue
        name = _unquote(text[m.start(1):m.end(1)])
        if what == "rename":
            rename(name, _unquote(text[m.start(2):m.end(2)]), pos)
            continue
        if what == "alter":
            semi = code.find(";", m.end(), limit)
            table = latest.get(name.lower())
            spans = _parts(code, m.end(), semi if semi >= 0 else limit)
            if len(spans) == 1 and (to := re.match(rf"RENAME\s+(?:TO|AS)\s+({_QNAME})\s*$",
                                                   code[slice(*spans[0])], re.I)):
                a = spans[0][0]
                rename(name, _unquote(text[a + to.start(1):a + to.end(1)]), a)
                continue
            if table is None:
                if spans and all(re.match(r"OWNER\s+TO\b", code[a:b], re.I) for a, b in spans):
                    continue  # pg_dump writes this for sequences too
                if changes is None:
                    skip(pos, f"ALTER of {name} not applied: the table is created in another file")
                    continue
                for a, b in spans:
                    first = _line_of(text, a)
                    changes.append({"op": "alter", "table": name, **_cite(lines, path, first), "postgres": postgres,
                                    "sql": "\n" * (first - 1) + text[a:b]})
                continue
            for a, b in spans:
                if not _alter(path, text, code, a, b, table):
                    skip(a, f"ALTER of {name} not understood")
            continue
        if re.search(r"\bTEMP(ORARY)?\b", code[pos:m.start(1)], re.I):
            skip(pos, f"temporary table {name} is not part of the data model")
            continue
        opened = re.compile(r"\s*\(").match(code, m.end())
        like = re.compile(rf"\s+LIKE\s+({_NAME})", re.I).match(code, m.end())
        if like and changes is not None:
            changes.append({"op": "create-like", "table": name, "like": _unquote(text[like.start(1):like.end(1)].split(".")[-1]),
                            **_cite(lines, path, _line_of(text, pos))})
            continue
        if not opened:
            skip(pos, f"table {name} has no column list (LIKE or AS SELECT)")
            continue
        depth, close = 1, opened.end()
        while close < limit:
            depth += (code[close] == "(") - (code[close] == ")")
            if not depth:
                break
            close += 1
        if depth:
            skip(pos, f"table {name} has unbalanced parentheses")
            continue
        fields, pk = [], []
        for a, b in _parts(code, opened.end(), close):
            if _is_constraint(code[a:b], postgres):
                if re.match(r"(CONSTRAINT(\s+\S+)?\s+)?PRIMARY\s+KEY\b", code[a:b], re.I):
                    pk = _key_columns(text, code, a, b)
                continue
            f = _column(path, text, code, a, b)
            if f is None:
                skip(a, f"column of {name} not understood")
                continue
            fields.append(f)
        line = _line_of(text, pos)
        table = {"name": name, "source": "sql", **_cite(lines, path, line), "fields": fields, "primary_key": pk}
        out.append(table)
        latest[name.lower()] = table
    for table in out:
        keys = {k.lower() for k in table["primary_key"]}
        for f in table["fields"]:
            if f.pop("primary_key", False) and f["name"].lower() not in keys:
                table["primary_key"].append(f["name"])
            if f["name"].lower() in keys:
                f["not_null"] = True
            f["required"] = f["not_null"] and "default" not in f and not f["generated"]
    return out


# --- B1 entities: App Engine models ----------------------------------------------------------

MODEL_BASES = {"Model", "Expando", "PolyModel"}


def _text(node, data: bytes) -> str:
    return data[node.start_byte:node.end_byte].decode("utf-8", "replace")


def _literal(node, data: bytes):
    """A Python literal from tree-sitter, or None if it is not a plain literal."""
    t = node.type
    if t == "string":
        s = _text(node, data)
        m = re.match(r"^[a-zA-Z]*('''|\"\"\"|'|\")(.*)\1$", s, re.S)
        return m.group(2) if m else None
    if t == "integer":
        try:
            return int(_text(node, data), 0)
        except ValueError:
            return None
    if t in ("true", "false"):
        return t == "true"
    if t in ("list", "tuple", "set"):
        vals = [_literal(c, data) for c in node.named_children]
        return vals if all(v is not None for v in vals) else None
    if t == "identifier" and _text(node, data) in ("True", "False"):
        return _text(node, data) == "True"
    return None


def python_models(path: str, data: bytes) -> list[dict]:
    tree = ts.Parser(_language("python")).parse(data)
    lines = data.decode("utf-8", "replace").split("\n")
    out = []
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        stack.extend(reversed(node.children))
        if node.type != "class_definition":
            continue
        name = _text(node.child_by_field_name("name"), data)
        sup = node.child_by_field_name("superclasses")
        bases = [_text(b, data) for b in sup.named_children] if sup else []
        body = node.child_by_field_name("body")
        fields = []
        for stmt in body.named_children if body else []:
            expr = stmt.named_children[0] if stmt.type == "expression_statement" and stmt.named_children else None
            if expr is None or expr.type != "assignment":
                continue
            left, right = expr.child_by_field_name("left"), expr.child_by_field_name("right")
            if left is None or right is None or left.type != "identifier" or right.type != "call":
                continue
            fn = _text(right.child_by_field_name("function"), data)
            if not fn.split(".")[-1].endswith("Property"):
                continue
            f = {"name": _text(left, data), "type": fn.split(".")[-1], "required": False,
                 "line": left.start_point[0] + 1}
            args = right.child_by_field_name("arguments")
            for a in args.named_children if args else []:
                if a.type == "keyword_argument":
                    k = _text(a.child_by_field_name("name"), data)
                    v = _literal(a.child_by_field_name("value"), data)
                    if k == "required" and isinstance(v, bool):
                        f["required"] = v
                    elif k == "choices" and isinstance(v, list):
                        f["choices"] = v
                    elif k == "default" and v is not None:
                        f["default"] = v
                    elif k == "reference_class":
                        f["references"] = _text(a.child_by_field_name("value"), data)
                elif f["type"] == "ReferenceProperty" and "references" not in f:
                    f["references"] = _text(a, data)
            fields.append(f)
        is_model = any(b.split(".")[-1] in MODEL_BASES for b in bases)
        if fields or is_model:
            line = node.start_point[0] + 1
            out.append({"name": name, "source": "appengine", **_cite(lines, path, line),
                        "bases": bases, "fields": fields})
    return out


def resolve_inheritance(entities: list[dict]) -> list[dict]:
    """App Engine models inherit fields from base models in the same organ. Keep only real models:
    classes whose ancestry reaches db/ndb Model, Expando or PolyModel."""
    classes = [e for e in entities if e["source"] == "appengine"]

    def parent_of(base: str, child: dict) -> dict | None:
        same = [c for c in classes if c["name"] == base.split(".")[-1] and c is not child]
        here = [c for c in same if c["file"] == child["file"] and c["line"] < child["line"]]
        if here:
            return max(here, key=lambda c: c["line"])
        return same[0] if len(same) == 1 else None  # two candidates: do not guess

    def is_model(e: dict, seen: frozenset = frozenset()) -> bool:
        for b in e.get("bases", []):
            short = b.split(".")[-1]
            if short in MODEL_BASES:
                return True
            parent = parent_of(b, e)
            if parent and short not in seen and is_model(parent, seen | {e["name"]}):
                return True
        return False

    def inherited(e: dict, seen: frozenset = frozenset()) -> list[dict]:
        out = []
        for b in e.get("bases", []):
            parent = parent_of(b, e)
            if parent and parent["name"] not in seen:
                for f in inherited(parent, seen | {e["name"]}) + parent["fields"]:
                    out.append({**f, "inherited_from": f.get("inherited_from", parent["name"]),
                                "file": f.get("file", parent["file"])})
        return out

    result = []
    for e in entities:
        if e["source"] != "appengine":
            result.append(e)
        elif is_model(e):
            own = {f["name"] for f in e["fields"]}
            extra = [f for f in inherited(e) if f["name"] not in own]
            result.append({**e, "fields": e["fields"] + extra})
    return result


# --- B1 entities and B2 routes: Java (JPA, Spring, JAX-RS) -----------------------------------

HTTP_ANNOTATIONS = {"GetMapping": "GET", "PostMapping": "POST", "PutMapping": "PUT", "DeleteMapping": "DELETE",
                    "PatchMapping": "PATCH", "RequestMapping": "ANY", "Path": None,
                    "GET": "GET", "POST": "POST", "PUT": "PUT", "DELETE": "DELETE",
                    "PATCH": "PATCH", "HEAD": "HEAD", "OPTIONS": "OPTIONS"}


def _annotations(node, data: bytes) -> dict[str, dict]:
    """{name: {"value": first string, key: value text}} for the annotations in a modifiers node."""
    out: dict[str, dict] = {}
    mods = next((c for c in node.children if c.type == "modifiers"), None)
    for a in mods.children if mods else []:
        if a.type not in ("annotation", "marker_annotation"):
            continue
        name = _text(a.child_by_field_name("name"), data).split(".")[-1]
        args: dict = {}
        al = a.child_by_field_name("arguments")
        for x in al.named_children if al else []:
            if x.type == "element_value_pair":
                k = _text(x.child_by_field_name("key"), data)
                v = x.child_by_field_name("value")
                if v is not None and v.type == "element_value_array_initializer" and v.named_children:
                    v = v.named_children[0]
                args[k] = (_text(v, data)[1:-1] if v is not None and v.type == "string_literal"
                           else _text(v, data) if v is not None else "")
            elif "value" not in args:
                if x.type == "element_value_array_initializer" and x.named_children:
                    x = x.named_children[0]  # {"/a", "/b"}: the first path
                args["value"] = _text(x, data)[1:-1] if x.type == "string_literal" else _text(x, data)
                if x.type != "string_literal":
                    args["computed"] = True
        out[name] = args
    return out


def java_facts(path: str, data: bytes) -> tuple[list[dict], list[dict]]:
    tree = ts.Parser(_language("java")).parse(data)
    lines = data.decode("utf-8", "replace").split("\n")
    entities, routes = [], []
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        stack.extend(reversed(node.children))
        if node.type != "class_declaration":
            continue
        cname = _text(node.child_by_field_name("name"), data)
        ann = _annotations(node, data)
        body = node.child_by_field_name("body")
        members = body.named_children if body else []
        if "Entity" in ann:
            fields = []
            for m in members:
                if m.type != "field_declaration":
                    continue
                mods = next((c for c in m.children if c.type == "modifiers"), None)
                mods_text = _text(mods, data) if mods else ""
                fann = _annotations(m, data)
                if "static" in mods_text.split() or "Transient" in fann:
                    continue
                ftype = _text(m.child_by_field_name("type"), data)
                for d in m.children_by_field_name("declarator"):
                    col = fann.get("Column", {})
                    f = {"name": _text(d.child_by_field_name("name"), data), "type": ftype,
                         "required": col.get("nullable") == "false" or "NotNull" in fann or "Id" in fann,
                         "line": d.start_point[0] + 1}
                    if col.get("length", "").isdigit():
                        f["max_length"] = int(col["length"])
                    if col.get("name"):
                        f["column"] = col["name"]
                    for rel in ("ManyToOne", "OneToMany", "OneToOne", "ManyToMany"):
                        if rel in fann:
                            f["relation"] = rel
                    if "Id" in fann:
                        f["primary_key"] = True
                    fields.append(f)
            line = node.start_point[0] + 1
            entities.append({"name": ann.get("Table", {}).get("name") or cname, "class": cname, "source": "jpa",
                             **_cite(lines, path, line), "fields": fields})
        base = next((ann[k].get("value", "") for k in ("RequestMapping", "Path") if k in ann), "")
        for m in members:
            if m.type != "method_declaration":
                continue
            mann = _annotations(m, data)
            verbs = [v for k, v in HTTP_ANNOTATIONS.items() if k in mann and v]
            sub = next((mann[k].get("value", "") for k in ("GetMapping", "PostMapping", "PutMapping",
                                                             "DeleteMapping", "PatchMapping", "RequestMapping", "Path")
                        if k in mann), None)
            if sub is None and not verbs:
                continue
            if "RequestMapping" in mann and "method" in mann["RequestMapping"]:
                verbs = [mann["RequestMapping"]["method"].split(".")[-1]]
            if any(a.get(k, {}).get("computed") for a in (ann, mann)
                   for k in HTTP_ANNOTATIONS if k.endswith("Mapping") or k == "Path"):
                routes.append({"kind": "http-route-unresolved", "method": (verbs or ["ANY"])[0], "path": "",
                               **_cite(lines, path, m.start_point[0] + 1)})
                continue
            route = "/" + "/".join(p.strip("/") for p in (base, sub or "") if p and p.strip("/"))
            line = m.start_point[0] + 1
            routes.append({"kind": "http-route", "method": (verbs or ["ANY"])[0], "path": route,
                           "handler": f"{cname}.{_text(m.child_by_field_name('name'), data)}",
                           **_cite(lines, path, m.child_by_field_name('name').start_point[0] + 1)})
    return entities, routes


# --- B2 routes: Kohana 2 controllers (Ushahidi v2, SwiftRiver) ---------------------------------

def kohana_routes(path: str, data: bytes) -> list[dict]:
    """Kohana 2: application/controllers/admin/reports.php, class Reports_Controller, public methods,
    URL /admin/reports/<method>. Kohana 3: class Controller_Bucket_Settings, methods action_<name>,
    URL /bucket/settings/<name>. Both default to the `index` method or action."""
    parts = PurePosixPath(path).parts
    lower = [p.lower() for p in parts]
    if "controllers" not in lower and "controller" not in lower:
        return []
    if "controllers" in lower:
        rel = parts[lower.index("controllers") + 1:]
        prefix = "/".join(p.lower() for p in rel)[: -len(".php")] if rel else ""
    else:
        prefix = ""
    tree = ts.Parser(_language("php")).parse(data)
    lines = data.decode("utf-8", "replace").split("\n")
    out = []
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        stack.extend(reversed(node.children))
        if node.type != "class_declaration":
            continue
        cname = _text(node.child_by_field_name("name"), data)
        k3 = cname.startswith("Controller_")
        parent = next((_text(c.named_children[0], data) for c in node.named_children
                       if c.type == "base_clause" and c.named_children), "")
        # CodeIgniter and the small MVCs like it: controllers/assets.php, class assets extends Controller
        plain = "controllers" in lower and parent.endswith("Controller") and b"namespace " not in data
        if not (k3 or plain or cname.endswith("_Controller")):
            continue
        base = "/".join(p.lower() for p in cname.split("_")[1:]) if k3 else prefix
        body = node.child_by_field_name("body")
        for m in body.named_children if body else []:
            if m.type != "method_declaration":
                continue
            mods = " ".join(_text(c, data) for c in m.children if c.type in ("visibility_modifier", "static_modifier"))
            mname = _text(m.child_by_field_name("name"), data)
            if "private" in mods or "protected" in mods or "static" in mods or mname.startswith("_"):
                continue
            if k3:
                if not mname.startswith("action_"):
                    continue
                mname = mname[len("action_"):]
            route = f"/{base}" if mname == "index" else f"/{base}/{mname}"
            out.append({"kind": "http-route", "method": "ANY", "path": route, "handler": f"{cname}::{mname}",
                        **_cite(lines, path, m.start_point[0] + 1)})
    return out


# --- B2 interfaces: App Engine yaml and Android manifest -------------------------------------

def _yaml_value(node, key: str):
    for k, v in node.value if isinstance(node, yaml.MappingNode) else []:
        if k.value == key:
            return v
    return None


def appengine_interfaces(path: str, text: str) -> list[dict]:
    doc = yaml.compose(text, Loader=yaml.SafeLoader)  # nodes keep the line each value is written on
    lines = text.split("\n")
    name = PurePosixPath(path).name.lower()
    kind, section, key = {"app.yaml": ("appengine-handler", "handlers", "url"),
                          "cron.yaml": ("cron", "cron", "url")}.get(name, ("queue", "queue", "name"))
    listed = _yaml_value(doc, section)
    out = []
    for item in listed.value if isinstance(listed, yaml.SequenceNode) else []:
        where = _yaml_value(item, key)
        if not isinstance(where, yaml.ScalarNode):
            continue

        def get(k: str) -> str | None:
            v = _yaml_value(item, k)
            return v.value if isinstance(v, yaml.ScalarNode) else None

        fact = {"kind": kind, "path": where.value}
        if kind == "appengine-handler":
            fact["handler"] = get("script") or get("static_dir") or get("static_files") or ""
            for k in ("login", "secure", "auth_fail_action"):
                if get(k) is not None:
                    fact[k] = get(k)
        elif kind == "cron":
            fact["schedule"] = get("schedule") or ""
        else:
            fact["rate"] = get("rate") or ""
        out.append({**fact, **_cite(lines, path, where.start_mark.line + 1)})
    return out


def android_interfaces(path: str, text: str) -> list[dict]:
    try:
        top = xmlmap.tree(text.encode("utf-8"))
    except xmlmap.EntityRefused:  # no entity expansion from untrusted XML
        return []
    lines = text.split("\n")
    out = []
    for tag in ("uses-permission", "receiver", "service", "activity", "provider"):
        for el in top.all(tag):
            name = el.attrs.get("android:name", "")
            if not name:
                continue
            fact = {"kind": "android-permission" if tag == "uses-permission" else f"android-{tag}", "path": name}
            if tag != "uses-permission":
                fact["actions"] = sorted({a.attrs.get("android:name", "") for a in el.all("action")} - {""})
            # a tag may span lines: cite the line that carries the name
            line = next((i for i in range(el.line, len(lines) + 1)
                         if f'"{name}"' in lines[i - 1] or f"'{name}'" in lines[i - 1]), el.line)
            out.append({**fact, **_cite(lines, path, line)})
    return out


# --- B3 the organ's own tests ------------------------------------------------------------------

def is_test_file(path: str) -> bool:
    p = PurePosixPath(path.lower())
    name = p.name
    if any(seg in ("test", "tests", "spec", "specs", "__tests__") for seg in p.parts[:-1]):
        return True
    return bool(re.match(r"^(test_.*\.py|.*_test\.py|.*tests?\.(java|php|cs|groovy)|.*_(spec|test)\.rb|.*\.(test|spec)\.js)$", name))


_TEST_PATTERNS = {
    "python": re.compile(r"^[ \t]*(?:async[ \t]+)?def[ \t]+(test\w*)[ \t]*\(", re.M),
    "php": re.compile(r"function[ \t]+(test\w*)[ \t]*\(", re.I),
    "ruby": re.compile(r"^[ \t]*(?:it|specify|test|should)[ \t(]+['\"]([^'\"\n]{1,200})['\"]|^[ \t]*def[ \t]+(test_\w+)", re.M),
    "csharp": re.compile(r"\[(?:TestMethod|Test|Fact|Theory)\b[^{;]*?\b(?:void|Task)[ \t]+(\w+)[ \t]*\(", re.S),
    "groovy": re.compile(r"^[ \t]*(?:def|void)[ \t]+(test\w*)[ \t]*\(|^[ \t]*def[ \t]+['\"]([^'\"\n]{1,200})['\"]", re.M),
    "javascript": re.compile(r"\b(?:it|test)[ \t]*\([ \t]*(['\"`])(.{1,200}?)\1"),
}
_JAVA_TEST = re.compile(r"@Test\b[^;{]*?\bvoid[ \t]+(\w+)[ \t]*\(|\bpublic[ \t]+void[ \t]+(test\w+)[ \t]*\(", re.S)


def old_tests(path: str, text: str, kind: str | None) -> dict:
    lines = text.split("\n")
    found = []
    if kind == "java":
        for m in _JAVA_TEST.finditer(text):
            name = m.group(1) or m.group(2)
            found.append({"name": name, "line": _line_of(text, m.start(1) if m.group(1) else m.start(2))})
    elif kind in _TEST_PATTERNS:
        for m in _TEST_PATTERNS[kind].finditer(text):
            name = m.group(2) if kind == "javascript" else next(g for g in m.groups() if g)
            group = 2 if kind == "javascript" else next(i for i, g in enumerate(m.groups(), 1) if g)
            found.append({"name": name, "line": _line_of(text, m.start(group))})
    for t in found:
        t["quote"] = _quote(lines, t["line"])
    return {"file": path, "language": kind, "tests": found}


# --- B4 secrets in the code (gitleaks, when installed) ------------------------------------------

def find_gitleaks(explicit: str | None = None) -> str | None:
    """Same rule as the OSV scanner: an explicit path is used only if it exists, never swapped."""
    import os
    import shutil
    from pathlib import Path
    explicit = explicit or os.environ.get("KODOKU_GITLEAKS")
    if explicit:
        return explicit if Path(explicit).is_file() else shutil.which(explicit)
    root = Path(__file__).resolve().parents[2] / ".tools"
    for c in (root / "gitleaks.exe", root / "gitleaks"):
        if c.is_file():
            return str(c)
    return shutil.which("gitleaks")


GITLEAKS_RULES = __import__("pathlib").Path(__file__).with_name("gitleaks.toml")


HIDDEN = b"[secret hidden by Kodoku]"
MIN_HIDDEN = 8  # shorter matches are too likely to be ordinary words


class MaskedReader:
    """Reads blobs with every secret gitleaks found replaced by HIDDEN, so no fact, dossier or model sees it.
    Only exact copies are caught: a secret written in another encoding (escaped, base64) is not."""

    def __init__(self, reader, values: set[str]):
        self._reader = reader
        self._values = sorted({v.encode("utf-8") for v in values if len(v) >= MIN_HIDDEN}, key=len, reverse=True)

    def read(self, oid: str) -> bytes:
        data = self._reader.read(oid)
        for v in self._values:
            if v in data:
                data = data.replace(v, HIDDEN)
        return data


def secret_scan(tool: str | list[str] | None, repo, sha: str, timeout: int = 600,
                values: set[str] | None = None) -> dict:
    """Secrets committed to the organ at the pinned commit (and its history, if fetched).
    Only rule, file, line and commit are kept: never the secret, the matched text or the author.
    The secret values go only into `values`, in memory, for MaskedReader; the report is read from
    gitleaks' stdout, so they are never written to disk."""
    import json
    import subprocess
    import tempfile
    from pathlib import Path
    if not tool:
        return {"tool": "gitleaks", "outcome": "not-installed", "findings": []}
    import os
    cmd = [tool] if isinstance(tool, str) else list(tool)
    # The organ is untrusted: its own config, ignore files and inline "gitleaks:allow" comments are not obeyed.
    # gitleaks runs git itself. No git setting of this machine reaches it: Git for Windows' system config
    # routes *.docx and *.pdf through a converter, which then runs on organ files and can hide what they hold.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("GITLEAKS", "GIT_"))}
    if (Path(repo) / ".gitleaksignore").exists():  # gitleaks always obeys this file in the scanned folder
        return {"tool": "gitleaks", "outcome": "error", "findings": [],
                "detail": "the scanned folder holds a .gitleaksignore, which gitleaks would obey; scan a bare fetch"}
    with tempfile.TemporaryDirectory(prefix="kodoku-leaks-") as tmp:
        (Path(tmp) / "empty.gitconfig").write_text("", encoding="utf-8")
        env.update({"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": str(Path(tmp) / "empty.gitconfig"),
                    "GIT_CONFIG_COUNT": "0", "HOME": tmp, "XDG_CONFIG_HOME": tmp, "GIT_TERMINAL_PROMPT": "0"})
        try:
            p = subprocess.run(cmd + ["git", "--no-banner", "--exit-code", "0", "--report-format", "json",
                                      "--config", str(GITLEAKS_RULES), "--gitleaks-ignore-path", tmp,
                                      "--ignore-gitleaks-allow", "--report-path", "-",
                                      "--no-color", "--log-opts", f"--no-textconv --no-ext-diff {sha}", str(Path(repo).resolve())],
                               capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, env=env, cwd=tmp)
        except (OSError, subprocess.TimeoutExpired) as e:
            return {"tool": "gitleaks", "outcome": "error", "detail": f"{type(e).__name__}", "findings": []}
        if p.returncode != 0:
            return {"tool": "gitleaks", "outcome": "error", "detail": (p.stderr or "")[-300:], "findings": []}
        # gitleaks logs git's own failures and still exits 0 with whatever it read before them
        failed = [ln for ln in (p.stderr or "").splitlines() if re.search(r"\sERR\s|\bfatal:", ln)]
        if failed:
            return {"tool": "gitleaks", "outcome": "error", "detail": " | ".join(failed)[-300:], "findings": []}
        try:
            raw = json.loads(p.stdout or "[]")
        except ValueError:
            return {"tool": "gitleaks", "outcome": "error", "detail": "report is not JSON", "findings": []}
    if not isinstance(raw, list):
        return {"tool": "gitleaks", "outcome": "error", "detail": "report is not a list", "findings": []}
    if values is not None:
        values.update(str(f["Secret"]) for f in raw if isinstance(f, dict) and f.get("Secret"))
    findings = [{"rule": str(f.get("RuleID", "")), "description": str(f.get("Description", ""))[:200],
                 "file": str(f.get("File", "")), "line": int(f.get("StartLine") or 0),
                 "commit": str(f.get("Commit", ""))[:40]}
                for f in raw if isinstance(f, dict)]
    return {"tool": "gitleaks", "outcome": "scanned", "findings": findings[:MAX_PER_KIND]}


# --- B5 history --------------------------------------------------------------------------------

FIX = re.compile(rb"\b(fix(e[sd])?|bug|crash|broken|error)\b", re.I)


def history(git, repo, sha: str, top: int = 15) -> dict:
    """Counts only. Author emails are hashed in memory to count people and then dropped.
    A shallow fetch has no history; then this says so instead of reporting one commit."""
    if git.run(["rev-parse", "--is-shallow-repository"], cwd=repo).strip() == b"true":
        return {"available": False, "reason": "shallow fetch; run drain with --history to deepen it"}
    log = git.run(["log", "--format=%x1e%aE%x1f%aI%x1f%s", "--name-only", sha], cwd=repo, timeout=600)
    commits, people, dates, fixes = 0, set(), [], 0
    churn: Counter = Counter()
    for block in log.split(b"\x1e")[1:]:
        head, _, names = block.partition(b"\n")
        parts = head.split(b"\x1f")
        if len(parts) < 3:
            continue
        commits += 1
        people.add(hashlib.sha256(parts[0].strip().lower()).hexdigest())
        dates.append(parts[1].decode("ascii", "replace"))
        fixes += bool(FIX.search(parts[2]))
        for n in names.splitlines():
            n = n.decode("utf-8", "replace").strip()
            if n and not is_vendored(n):
                churn[n] += 1
    dates.sort()
    return {"available": True, "commits": commits, "contributors": len(people), "first_commit": dates[0] if dates else None,
            "last_commit": dates[-1] if dates else None, "fix_commits": fixes,
            "most_changed": [{"file": f, "commits": c} for f, c in churn.most_common(top)]}
