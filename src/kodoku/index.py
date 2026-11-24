"""Inventory an organ's files and index the code with tree-sitter.

The index is the ground truth the assessor agent reads before any model sees source code:
every class, function and method with its exact line range.
"""

from __future__ import annotations

import fnmatch
from dataclasses import dataclass, field
from functools import lru_cache

import tree_sitter as ts
import tree_sitter_java
import tree_sitter_javascript
import tree_sitter_php
import tree_sitter_python
import tree_sitter_ruby

from .gitrepo import TreeEntry

MAX_FILE_BYTES = 1_000_000
BINARY_SNIFF_BYTES = 8000

EXTENSIONS = {
    ".py": "python", ".pyw": "python",
    ".php": "php", ".php3": "php", ".php4": "php", ".php5": "php", ".phtml": "php",
    ".java": "java",
    ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript", ".jsx": "javascript",
    ".rb": "ruby", ".rake": "ruby",
}

VENDORED_DIRS = {
    "node_modules", "vendor", "vendors", "third_party", "third-party", "thirdparty",
    "bower_components", "jspm_packages", "3rd", "3rdparty", "3rd-party",
}

_GRAMMARS = {
    "python": tree_sitter_python,
    "php": tree_sitter_php,
    "java": tree_sitter_java,
    "javascript": tree_sitter_javascript,
    "ruby": tree_sitter_ruby,
}


@lru_cache(maxsize=None)
def _language(lang: str) -> ts.Language:
    mod = _GRAMMARS[lang]
    return ts.Language(mod.language_php() if lang == "php" else mod.language())


@lru_cache(maxsize=None)
def _tags_query(lang: str) -> ts.Query:
    return ts.Query(_language(lang), _GRAMMARS[lang].TAGS_QUERY)


def language_of(path: str) -> str | None:
    name = path.rsplit("/", 1)[-1].lower()
    dot = name.rfind(".")
    return EXTENSIONS.get(name[dot:]) if dot > 0 else None


def excluded(path: str, patterns: tuple[str, ...]) -> bool:
    """A pattern ending in '/' excludes that directory; otherwise it is a glob on the full path."""
    for pat in patterns:
        if pat.endswith("/"):
            if path.startswith(pat) or ("/" + pat) in ("/" + path):
                return True
        elif fnmatch.fnmatchcase(path, pat):
            return True
    return False


def is_vendored(path: str) -> bool:
    return any(part.lower() in VENDORED_DIRS for part in path.split("/")[:-1])


def is_minified(path: str, data: bytes) -> bool:
    if path.lower().endswith((".min.js", "-min.js")):
        return True
    lines = data.split(b"\n")
    longest = max((len(x) for x in lines), default=0)
    return longest > 2000 and len(data) / max(len(lines), 1) > 200


def count_lines(data: bytes) -> int:
    """Number of lines as an editor shows them: a final line without a newline still counts."""
    if not data:
        return 0
    return data.count(b"\n") + (0 if data.endswith(b"\n") else 1)


@dataclass
class FileIndex:
    path: str
    language: str
    lines: int
    parse_errors: bool
    definitions: list[dict] = field(default_factory=list)
    # True when tree-sitter hit its match limit, so some definitions may be missing.
    definitions_truncated: bool = False


@dataclass
class Skip:
    path: str
    reason: str


def classify(entry: TreeEntry, exclude: tuple[str, ...]) -> str | None:
    """Reason a file will not be indexed, decided before reading it, or None to read it."""
    if not entry.path_ok:
        return "undecodable-path"
    if excluded(entry.path, exclude):
        return "excluded-by-jar"
    if language_of(entry.path) is None:
        return "unsupported-language"
    if is_vendored(entry.path):
        return "vendored"
    if entry.size is not None and entry.size > MAX_FILE_BYTES:
        return "too-large"
    return None


def index_source(path: str, lang: str, data: bytes) -> FileIndex:
    tree = ts.Parser(_language(lang)).parse(data)
    defs = set()
    cursor = ts.QueryCursor(_tags_query(lang))
    for _, caps in cursor.matches(tree.root_node):
        kinds = [k for k in caps if k.startswith("definition.")]
        names = caps.get("name", [])
        if not kinds or not names:
            continue
        name_node = names[0]
        for k in kinds:
            for node in caps[k]:
                name = (name_node.text or b"").decode("utf-8", "replace")
                defs.add((node.start_point[0] + 1, node.end_point[0] + 1, k.split(".", 1)[1], name))
    definitions = [
        {"kind": kind, "name": name, "start_line": s, "end_line": e}
        for s, e, kind, name in sorted(defs)
    ]
    return FileIndex(path, lang, count_lines(data), tree.root_node.has_error, definitions,
                     definitions_truncated=cursor.did_exceed_match_limit)
