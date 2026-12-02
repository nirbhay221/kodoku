"""Read-only tools an assessor uses to study one organ at its pinned commit.

Everything is read from git objects, never from a checkout, and nothing runs organ code. The
tools are compact and structure-first (outline before excerpt), following the repository
navigation research (RepoNav, LocAgent): an agent that sees a file's definitions and line ranges
picks the right code more often than one handed flat snippets.

Organ content is untrusted. Tool results are data for the model, and every claim it makes from
them is re-checked by `verify` before it reaches a dossier.
"""

from __future__ import annotations

import fnmatch
import posixpath
import re

from .agent import Tool, ToolFailure
from .gitrepo import BlobReader, TreeEntry
from .index import BINARY_SNIFF_BYTES, MAX_FILE_BYTES, excluded, is_minified, is_vendored, language_of

MAX_EXCERPT_LINES = 250
MAX_LIST = 200
MAX_HITS = 60

DOC_EXT = {".md", ".markdown", ".rst", ".txt", ".adoc", ".textile"}
DOC_NAMES = ("readme", "install", "changelog", "changes", "history", "contributing", "security", "usage")
CONFIG_EXT = {".sql", ".xml", ".yml", ".yaml", ".json", ".properties", ".ini", ".cfg", ".conf", ".toml",
              ".htaccess", ".env", ".gradle", ".pom", ".sh", ".bat", ".cmd", ".html", ".htm", ".tpl", ".erb",
              ".jsp", ".vm", ".ftl", ".mustache", ".hbs"}
TEST_DIRS = {"test", "tests", "spec", "specs", "__tests__", "testing", "unittests", "integration_tests"}
_TEST_NAME = re.compile(r"(^test_.*|.*_test\.\w+$|.*tests?\.(java|js|php|rb|py)$|.*\.(spec|test)\.\w+$|.*_spec\.rb$)", re.I)


def file_kind(path: str) -> str:
    """source | test | docs | config | other. Tests win over source; docs and config by extension."""
    name = posixpath.basename(path).lower()
    parts = {p.lower() for p in path.split("/")[:-1]}
    ext = posixpath.splitext(name)[1]
    if language_of(path) and (parts & TEST_DIRS or _TEST_NAME.match(name)):
        return "test"
    if language_of(path):
        return "source"
    if ext in DOC_EXT or name.startswith(DOC_NAMES):
        return "docs"
    if ext in CONFIG_EXT or name in {"makefile", "dockerfile", "procfile", "app.yaml", "cron.yaml"}:
        return "config"
    return "other"


def _stem(path: str) -> str:
    name = posixpath.basename(path).rsplit(".", 1)[0]
    return re.sub(r"(^|[_.-])(tests?|spec)(?=[_.-]|$)|(Tests?|Spec|IT)$|^Test(?=[A-Z])", "", name).strip("_.-").lower()


def split_lines(data: bytes) -> list[str]:
    """Lines as `count_lines` counts them: split on LF, drop a trailing CR, no phantom last line."""
    text = data.decode("utf-8", "replace")
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return [ln[:-1] if ln.endswith("\r") else ln for ln in lines]


class OrganView:
    """One organ at one commit. Text files are decoded on first use and kept for the run."""

    def __init__(self, organ_id: str, commit: str, entries: list[TreeEntry], reader: BlobReader,
                 index_files: list[dict], exclude: tuple[str, ...] = ()):
        self.organ_id = organ_id
        self.commit = commit
        self._reader = reader
        self.used_excludes = tuple(x for x in exclude if any(excluded(e.path, (x,)) for e in entries))
        self._outline = {f["path"]: f for f in index_files}
        self._entries: dict[str, TreeEntry] = {}
        for e in entries:
            if (e.kind == "blob" and not e.is_symlink and e.path_ok and (e.size or 0) <= MAX_FILE_BYTES
                    and not excluded(e.path, exclude) and not is_vendored(e.path)
                    and file_kind(e.path) != "other"):
                self._entries[e.path] = e
        self._lines: dict[str, list[str] | None] = {}
        self._tests: dict[str, list[str]] | None = None

    def paths(self) -> list[str]:
        return sorted(self._entries)

    def lines(self, path: str) -> list[str] | None:
        """None for files that turn out binary or minified."""
        if path not in self._entries:
            return None
        if path not in self._lines:
            data = self._reader.read(self._entries[path].oid)
            bad = b"\0" in data[:BINARY_SNIFF_BYTES] or (path.endswith(".js") and is_minified(path, data))
            self._lines[path] = None if bad else split_lines(data)
        return self._lines[path]

    def tests_for(self, path: str) -> list[str]:
        """Old tests named after a source file (FooTest.java, test_foo.py for Foo), the link that is right most
        often. The project's own tests are a second, independent word on what its code was meant to do."""
        if self._tests is None:
            self._tests = {}
            for p in self._entries:
                if file_kind(p) == "test":
                    self._tests.setdefault(_stem(p), []).append(p)
        ext, top = posixpath.splitext(path)[1], path.split("/")[0]
        near = [p for p in self._tests.get(_stem(path), []) if posixpath.splitext(p)[1] == ext and p != path]
        return sorted(near, key=lambda p: (p.split("/")[0] != top, p))[:3]

    def names_in(self, path: str, start: int, end: int) -> set[str]:
        """Names of the functions and methods that hold, or stand in, these lines."""
        return {d["name"].split(".")[-1].split("::")[-1] for d in self._outline.get(path, {}).get("definitions", [])
                if d["start_line"] <= end and d["end_line"] >= start and len(d["name"]) > 3 and "class" not in d["kind"]}

    def _need(self, path: str) -> list[str]:
        if not isinstance(path, str) or path not in self._entries:
            near = [p for p in self._entries if posixpath.basename(p) == posixpath.basename(str(path))][:5]
            hint = f"; files with that name: {', '.join(near)}" if near else ""
            raise ToolFailure(f"{path!r} is not a readable text file in this organ{hint}")
        lines = self.lines(path)
        if lines is None:
            raise ToolFailure(f"{path!r} is binary or minified")
        return lines

    # --- tool handlers -------------------------------------------------------------------

    def list_files(self, args: dict) -> str:
        prefix = args.get("prefix", "").strip("/")
        kind = args.get("kind", "all")
        page = args.get("page", 1)
        rows = [p for p in self.paths()
                if (not prefix or p == prefix or p.startswith(prefix + "/"))
                and (kind == "all" or file_kind(p) == kind)]
        chunk = rows[(page - 1) * MAX_LIST: page * MAX_LIST]
        if not chunk:
            return f"no files (total matching: {len(rows)})"
        out = [f"{p}  [{file_kind(p)}]" for p in chunk]
        more = len(rows) - page * MAX_LIST
        if more > 0:
            out.append(f"... {more} more; call again with page={page + 1}")
        return "\n".join(out)

    def file_outline(self, args: dict) -> str:
        path = args["path"]
        lines = self._need(path)
        head = f"{path}: {len(lines)} lines, {file_kind(path)}"
        f = self._outline.get(path)
        if f is None:
            heads = [f"{i}: {ln.strip()[:120]}" for i, ln in enumerate(lines, 1)
                     if re.match(r"\s*(#{1,4} |create table|<\w+[^>]*name=|\[\w)", ln, re.I)][:80]
            return head + ("\n" + "\n".join(heads) if heads else "\n(no outline for this file type; use read_excerpt)")
        defs = [f"{d['start_line']}-{d['end_line']} {d['kind']} {d['name']}" for d in f["definitions"]]
        note = " (parse errors present)" if f.get("parse_errors") else ""
        return head + note + "\n" + ("\n".join(defs) if defs else "(no definitions found)")

    def search_code(self, args: dict) -> str:
        needle = args["text"].lower()
        prefix = args.get("path_prefix", "").strip("/")
        glob = args.get("path_glob", "")
        hits, scanned = [], 0
        for p in self.paths():
            if prefix and not p.startswith(prefix + "/") and p != prefix:
                continue
            if glob and not fnmatch.fnmatchcase(p, glob):
                continue
            lines = self.lines(p)
            if lines is None:
                continue
            scanned += 1
            for i, ln in enumerate(lines, 1):
                if needle in ln.lower():
                    hits.append(f"{p}:{i}: {ln.strip()[:200]}")
                    if len(hits) >= MAX_HITS:
                        return "\n".join(hits) + f"\n[stopped at {MAX_HITS} hits; narrow with path_prefix or path_glob]"
        return "\n".join(hits) if hits else f"no match in {scanned} files"

    def find_symbol(self, args: dict) -> str:
        name = args["name"].lower()
        hits = []
        for path, f in sorted(self._outline.items()):
            for d in f["definitions"]:
                if name in d["name"].lower():
                    hits.append(f"{path}:{d['start_line']}-{d['end_line']} {d['kind']} {d['name']}")
        if not hits:
            return "no definition matches; try search_code"
        extra = f"\n[{len(hits) - MAX_HITS} more]" if len(hits) > MAX_HITS else ""
        return "\n".join(hits[:MAX_HITS]) + extra

    def read_excerpt(self, args: dict) -> str:
        path, start, end = args["path"], args["start"], args["end"]
        lines = self._need(path)
        if start > len(lines):
            raise ToolFailure(f"{path!r} has only {len(lines)} lines")
        if end < start:
            raise ToolFailure("end is before start")
        end = min(end, len(lines), start + MAX_EXCERPT_LINES - 1)
        width = len(str(end))
        body = "\n".join(f"{i:>{width}}| {lines[i - 1]}" for i in range(start, end + 1))
        return f"{path} lines {start}-{end} of {len(lines)}\n{body}"

    def tools(self) -> list[Tool]:
        kinds = ["all", "source", "test", "docs", "config"]
        return [
            Tool("list_files", "List readable files in the organ, optionally under a folder and of one kind. "
                 "Kinds: source, test, docs (README and similar), config (SQL, XML, YAML, templates).",
                 {"type": "object", "additionalProperties": False, "properties": {
                     "prefix": {"type": "string", "maxLength": 500},
                     "kind": {"enum": kinds},
                     "page": {"type": "integer", "minimum": 1, "maximum": 1000}}},
                 self.list_files),
            Tool("file_outline", "The structure of one file: its classes, functions and methods with line "
                 "ranges, or headings for docs and config. Read this before reading code.",
                 {"type": "object", "additionalProperties": False, "required": ["path"],
                  "properties": {"path": {"type": "string", "minLength": 1, "maxLength": 500}}},
                 self.file_outline),
            Tool("search_code", "Case-insensitive plain-text search (not a regex) across the organ's readable "
                 "files. Returns path:line: text.",
                 {"type": "object", "additionalProperties": False, "required": ["text"], "properties": {
                     "text": {"type": "string", "minLength": 2, "maxLength": 200},
                     "path_prefix": {"type": "string", "maxLength": 500},
                     "path_glob": {"type": "string", "maxLength": 200}}},
                 self.search_code),
            Tool("find_symbol", "Find classes, functions and methods whose name contains the given text.",
                 {"type": "object", "additionalProperties": False, "required": ["name"],
                  "properties": {"name": {"type": "string", "minLength": 2, "maxLength": 200}}},
                 self.find_symbol),
            Tool("read_excerpt", f"Read numbered lines of one file, at most {MAX_EXCERPT_LINES} lines per call. "
                 "Cite these exact line numbers.",
                 {"type": "object", "additionalProperties": False, "required": ["path", "start", "end"],
                  "properties": {"path": {"type": "string", "minLength": 1, "maxLength": 500},
                                 "start": {"type": "integer", "minimum": 1},
                                 "end": {"type": "integer", "minimum": 1}}},
                 self.read_excerpt),
        ]
