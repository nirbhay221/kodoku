"""Check that a citation (file + line range) really exists in an organ at its pinned commit.

A rule whose citation fails here never reaches the Judge.
"""

from __future__ import annotations

from dataclasses import dataclass

from .gitrepo import BlobReader, TreeEntry
from .index import count_lines


@dataclass(frozen=True)
class CitationResult:
    ok: bool
    reason: str = ""


class CitationChecker:
    def __init__(self, entries: list[TreeEntry], reader: BlobReader):
        self._entries = {e.path: e for e in entries if e.path_ok}
        self._reader = reader
        self._line_counts: dict[str, int] = {}

    def lines_in(self, path: str) -> int | None:
        entry = self._entries.get(path)
        if entry is None or entry.is_symlink or entry.is_submodule:
            return None
        if path not in self._line_counts:
            self._line_counts[path] = count_lines(self._reader.read(entry.oid))
        return self._line_counts[path]

    def check(self, file: object, lines: object) -> CitationResult:
        if not isinstance(file, str) or not file:
            return CitationResult(False, "file must be a non-empty string")
        entry = self._entries.get(file)
        if entry is None:
            return CitationResult(False, f"{file!r} is not a file in this commit")
        if entry.is_symlink:
            return CitationResult(False, f"{file!r} is a symlink, cite its target instead")
        if entry.is_submodule:
            return CitationResult(False, f"{file!r} is a submodule, not a file")
        if (
            not isinstance(lines, (list, tuple)) or len(lines) != 2
            or not all(isinstance(x, int) and not isinstance(x, bool) for x in lines)
        ):
            return CitationResult(False, "lines must be [start, end] integers")
        start, end = lines
        total = self.lines_in(file) or 0
        if start < 1 or end < start:
            return CitationResult(False, f"bad range {start}-{end}")
        if end > total:
            return CitationResult(False, f"range {start}-{end} is past the end of {file!r} ({total} lines)")
        return CitationResult(True)
