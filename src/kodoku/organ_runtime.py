"""Runtime for a raised organ: a contract (tools with JSON schemas) plus an implementation module.

The same runtime runs the organ inside Burn's tests and behind the gateway (fuse.py), so what is
tested is what is served. It enforces the contract on every call:
- arguments are validated against the tool's input schema, results against its output schema;
- an implementation that raises ValueError is reporting a broken rule: the caller gets an error
  result with the message, never a crash.

The implementation's only state is a `Store`: plain records in SQLite (in memory for tests).
"""

from __future__ import annotations

import ast
import importlib.util
import json
import sqlite3
import threading
import uuid
from pathlib import Path
from types import ModuleType
from typing import Any

import jsonschema

ALLOWED_IMPORTS = {"re", "datetime", "math", "uuid", "json", "hashlib", "unicodedata", "difflib", "typing",
                   "dataclasses", "string", "itertools", "functools", "collections", "decimal", "statistics",
                   "enum", "zoneinfo"}
TEST_IMPORTS = ALLOWED_IMPORTS | {"hypothesis", "pytest", "harness"}
FORBIDDEN_NAMES = {"eval", "exec", "compile", "open", "__import__", "globals", "locals", "vars", "input",
                   "breakpoint", "exit", "quit", "help", "memoryview", "setattr", "delattr",
                   # reach private state or class internals by string or by type, around the attribute checks
                   "getattr", "hasattr", "type", "object", "super", "dir", "classmethod", "staticmethod", "property"}
# Names that evaluate strings or walk attributes by name inside C code, so the checks below cannot see them:
# str.format / format_map / string.Formatter resolve "{0.__class__}" with the real getattr, and
# typing.get_type_hints / ForwardRef evaluate annotation strings. Blocked as attributes, names and imports.
FORBIDDEN_ATTRS = {"format", "format_map", "vformat", "Formatter", "get_type_hints", "ForwardRef",
                   "make_dataclass", "attrgetter", "methodcaller"}


class Store:
    """Records by entity name. Each record is a JSON object with a string `id`."""

    BUSY_MS = 5000

    def __init__(self, path: str | Path = ":memory:"):
        # Autocommit mode, so every write opens its own BEGIN IMMEDIATE: a deferred transaction that
        # upgrades to a write returns SQLITE_BUSY at once and ignores the busy timeout.
        self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None,
                                   timeout=self.BUSY_MS / 1000)
        self._lock = threading.Lock()
        self._db.execute(f"PRAGMA busy_timeout = {self.BUSY_MS}")
        if str(path) != ":memory:":
            self._db.execute("PRAGMA journal_mode = WAL")  # readers do not block the one writer
            self._db.execute("PRAGMA synchronous = NORMAL")
        self._write("CREATE TABLE IF NOT EXISTS records (entity TEXT, id TEXT, body TEXT, PRIMARY KEY (entity, id))", ())
        self._write("CREATE TABLE IF NOT EXISTS versions (entity TEXT PRIMARY KEY, n INTEGER)", ())
        self._write("CREATE TABLE IF NOT EXISTS handed (link TEXT, sha TEXT, n INTEGER, PRIMARY KEY (link, sha))", ())

    def _write(self, sql: str, params: tuple) -> sqlite3.Cursor:
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                cur = self._db.execute(sql, params)
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")
        return cur

    def put(self, entity: str, record: dict) -> str:
        if not isinstance(entity, str) or not entity or not isinstance(record, dict):
            raise TypeError("put(entity: str, record: dict)")
        rec = dict(record)
        rec["id"] = str(rec.get("id") or uuid.uuid4().hex)
        self.apply([(entity, rec["id"], json.dumps(rec, sort_keys=True, default=str))], {})
        return rec["id"]

    def version(self, entity: str) -> int:
        with self._lock:
            row = self._db.execute("SELECT n FROM versions WHERE entity=?", (entity,)).fetchone()
        return row[0] if row else 0

    def apply(self, changes: list[tuple[str, str, str | None]], expected: dict[str, int]) -> None:
        """Write every change or none, in one transaction. `expected` holds the version of each entity the
        call looked at: if another process changed one since, nothing is written."""
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                for entity, n in expected.items():
                    row = self._db.execute("SELECT n FROM versions WHERE entity=?", (entity,)).fetchone()
                    if (row[0] if row else 0) != n:
                        raise Rejected("the records changed while this ran; nothing was changed, try again")
                for entity, rid, body in changes:
                    if body is None:
                        self._db.execute("DELETE FROM records WHERE entity=? AND id=?", (entity, rid))
                    else:
                        self._db.execute("INSERT OR REPLACE INTO records VALUES (?, ?, ?)", (entity, rid, body))
                for entity in {c[0] for c in changes}:
                    self._db.execute("INSERT INTO versions VALUES (?, 1) ON CONFLICT(entity) DO UPDATE SET n = n + 1",
                                     (entity,))
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    def handed(self, link: str) -> dict[str, int]:
        """How often each record was handed on over a link, so a pass starts with those that waited longest."""
        with self._lock:
            return dict(self._db.execute("SELECT sha, n FROM handed WHERE link=?", (link,)).fetchall())

    def mark_handed(self, link: str, sha: str) -> None:
        self._write("INSERT INTO handed VALUES (?, ?, 1) ON CONFLICT(link, sha) DO UPDATE SET n = n + 1", (link, sha))

    def get(self, entity: str, id: str) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT body FROM records WHERE entity=? AND id=?", (entity, str(id))).fetchone()
        return json.loads(row[0]) if row else None

    def all(self, entity: str) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT body FROM records WHERE entity=? ORDER BY id", (entity,)).fetchall()
        return [json.loads(r[0]) for r in rows]

    def snapshot(self) -> list[tuple]:
        """Every record. For Burn's checks that a call changed nothing; organs cannot reach it."""
        with self._lock:
            return self._db.execute("SELECT entity, id, body FROM records ORDER BY entity, id").fetchall()

    def find(self, entity: str, **equals: Any) -> list[dict]:
        return [r for r in self.all(entity) if all(r.get(k) == v for k, v in equals.items())]

    def delete(self, entity: str, id: str) -> bool:
        if self.get(entity, str(id)) is None:
            return False
        self.apply([(entity, str(id), None)], {})
        return True


class Txn:
    """What one tool call sees of the store. Its writes stay here until the call has succeeded and its answer
    fits the contract; then all of them are written at once, or none. A crash, timeout, refusal or bad answer
    half way through leaves the records untouched, and a tool that says read_only cannot write at all."""

    def __init__(self, store: Store, read_only: bool = False):
        self.store, self.read_only = store, read_only
        self._seen: dict[str, int] = {}
        self._changes: dict[tuple[str, str], str | None] = {}

    def _look(self, entity: str) -> None:
        if entity not in self._seen:
            self._seen[entity] = self.store.version(entity)

    def _may_write(self) -> None:
        if self.read_only:
            raise TypeError("this tool is read_only, so it cannot change records")

    def put(self, entity: str, record: dict) -> str:
        if not isinstance(entity, str) or not entity or not isinstance(record, dict):
            raise TypeError("put(entity: str, record: dict)")
        self._may_write()
        self._look(entity)
        rec = dict(record)
        rec["id"] = str(rec.get("id") or uuid.uuid4().hex)
        self._changes[entity, rec["id"]] = json.dumps(rec, sort_keys=True, default=str)
        return rec["id"]

    def get(self, entity: str, id: str) -> dict | None:
        self._look(entity)
        key = (entity, str(id))
        if key in self._changes:
            body = self._changes[key]
            return json.loads(body) if body is not None else None
        return self.store.get(entity, str(id))

    def all(self, entity: str) -> list[dict]:
        self._look(entity)
        out = {r["id"]: r for r in self.store.all(entity)}
        for (e, rid), body in self._changes.items():
            if e == entity:
                out.pop(rid, None)
                if body is not None:
                    out[rid] = json.loads(body)
        return [out[k] for k in sorted(out)]

    def find(self, entity: str, **equals: Any) -> list[dict]:
        return [r for r in self.all(entity) if all(r.get(k) == v for k, v in equals.items())]

    def delete(self, entity: str, id: str) -> bool:
        self._may_write()
        if self.get(entity, id) is None:
            return False
        self._changes[entity, str(id)] = None
        return True

    def commit(self) -> None:
        if self._changes:
            self.store.apply([(e, i, b) for (e, i), b in self._changes.items()], self._seen)


class Rejected(Exception):
    """The organ refused a call: bad arguments, a broken rule, or a declined confirmation."""


# --- code checks shared by Raise and Burn --------------------------------------------------

def code_problems(source: str, allowed: set[str]) -> list[str]:
    """Static checks on generated code. This is a guard against mistakes, not a security boundary:
    no static check of Python is complete. The boundaries are processes: Burn runs generated code in a
    separate, time-limited process with no secrets, and the gateway runs each organ in a locked-down
    worker (isolation.py)."""
    try:
        tree = ast.parse(source)
    except SyntaxError as e:
        return [f"syntax error at line {e.lineno}: {e.msg}"]
    problems = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name.split(".")[0] not in allowed:
                    problems.append(f"line {node.lineno}: import {a.name} is not allowed")
        elif isinstance(node, ast.ImportFrom):
            if node.level or (node.module or "").split(".")[0] not in allowed:
                problems.append(f"line {node.lineno}: from {node.module} import is not allowed")
            for a in node.names:
                if a.name in FORBIDDEN_ATTRS or a.name in FORBIDDEN_NAMES or a.name.startswith("_") or a.name == "*":
                    problems.append(f"line {node.lineno}: import of {a.name} is not allowed")
        elif isinstance(node, ast.Name) and (node.id in FORBIDDEN_NAMES or node.id in FORBIDDEN_ATTRS):
            problems.append(f"line {node.lineno}: {node.id} is not allowed")
        elif isinstance(node, ast.Name) and node.id.startswith("__"):
            problems.append(f"line {node.lineno}: dunder name {node.id} is not allowed")
        elif isinstance(node, ast.Attribute) and node.attr in FORBIDDEN_ATTRS:
            problems.append(f"line {node.lineno}: .{node.attr} is not allowed (use an f-string)")
        elif isinstance(node, ast.Attribute) and node.attr.startswith("__") and node.attr.endswith("__"):
            problems.append(f"line {node.lineno}: dunder attribute {node.attr} is not allowed")
        elif isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            problems.append(f"line {node.lineno}: private attribute {node.attr} is not allowed")
    return sorted(set(problems))


def signature_problems(source: str, contract: dict) -> list[str]:
    """Every tool needs `def <name>(store, *, <input properties>)` with no other required parameter."""
    tree = ast.parse(source)
    funcs = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    problems = []
    for tool in contract["tools"]:
        fn = funcs.get(tool["name"])
        if fn is None:
            problems.append(f"missing function {tool['name']}")
            continue
        a = fn.args
        if [x.arg for x in a.posonlyargs + a.args] != ["store"]:
            problems.append(f"{tool['name']}: the only positional parameter must be `store`")
        props = tool["input_schema"].get("properties", {})
        required = set(tool["input_schema"].get("required", []))
        kw = {x.arg: d for x, d in zip(a.kwonlyargs, a.kw_defaults)}
        for name in props:
            if name not in kw and a.kwarg is None:
                problems.append(f"{tool['name']}: keyword-only parameter {name} is missing")
        for name, default in kw.items():
            if name not in props:
                problems.append(f"{tool['name']}: parameter {name} is not in the input schema")
            elif default is None and name not in required:
                problems.append(f"{tool['name']}: optional input {name} needs a default")
    return problems


def load_impl(path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"kodoku_impl_{uuid.uuid4().hex}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


# --- the organ -----------------------------------------------------------------------------

class Organ:
    def __init__(self, contract: dict, impl: ModuleType, store: Store | None = None):
        self.contract = contract
        self.impl = impl
        self.store = store or Store()
        self.tools = {t["name"]: t for t in contract["tools"]}

    @classmethod
    def from_dir(cls, folder: str | Path, impl_file: str = "impl.py", store: Store | None = None) -> "Organ":
        folder = Path(folder)
        contract = json.loads((folder / "contract.json").read_text(encoding="utf-8"))
        return cls(contract, load_impl(folder / impl_file), store)

    def call(self, name: str, /, **args: Any) -> dict:
        """Run one tool with the contract enforced. Confirmation is the gateway's job (fuse.py).
        `name` is positional-only, so a tool may have an input called `name`."""
        tool = self.tools.get(name)
        if tool is None:
            raise Rejected(f"unknown tool {name}")
        err = _first_error(tool["input_schema"], args)
        if err:
            raise Rejected(f"invalid arguments: {err}")
        try:  # JSON allows a lone surrogate; UTF-8 and the worker's pipe do not
            json.dumps(args, ensure_ascii=False, default=str).encode("utf-8")
        except UnicodeEncodeError:
            raise Rejected("invalid arguments: text is not valid Unicode") from None
        txn = Txn(self.store, tool["read_only"])
        if isinstance(self.impl, ModuleType):  # in-process: Burn's own subprocess and unit tests
            try:
                out = getattr(self.impl, name)(txn, **args)
            except ValueError as e:
                raise Rejected(str(e)) from e
            try:  # same JSON round trip as the worker, so what is tested is what is served
                out = json.loads(json.dumps(out, allow_nan=False))
            except (TypeError, ValueError) as e:
                raise RuntimeError(f"{name} result is not JSON: {str(e)[:200]}") from e
        else:  # an isolation.OrganProcess: the gateway's path
            out = self.impl.call(name, args, txn)
        err = _first_error(tool["output_schema"], out)
        if err:
            raise RuntimeError(f"{name} broke its output schema: {err}")
        txn.commit()
        return out


def _first_error(schema: dict, value: Any) -> str | None:
    errors = sorted(jsonschema.Draft202012Validator(schema).iter_errors(value), key=lambda e: list(e.absolute_path))
    if not errors:
        return None
    e = errors[0]
    return f"{'/'.join(str(p) for p in e.absolute_path) or '(top level)'}: {e.message[:200]}"


CONFIRM_SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}

