"""Detect an organ's license from the license files it ships.

Detection uses distinctive phrases from each license's own text. When no phrase matches,
the result is empty rather than a guess. Only files at the repo root count as the organ's
license; license files deeper in the tree (often vendored code) are listed separately.
"""

from __future__ import annotations

import re

LICENSE_NAME_RE = re.compile(
    r"^(licen[cs]e|copying|copyright|unlicense|notice)([.-].*)?$", re.IGNORECASE
)

# Order matters: more specific licenses first (AGPL and LGPL texts mention the GPL).
_FINGERPRINTS: list[tuple[str, list[str]]] = [
    ("AGPL-3.0", ["gnu affero general public license", "version 3"]),
    ("LGPL-3.0", ["gnu lesser general public license", "version 3"]),
    ("LGPL-2.1", ["gnu lesser general public license", "version 2.1"]),
    ("LGPL-2.0", ["gnu library general public license", "version 2"]),
    ("GPL-3.0", ["gnu general public license", "version 3"]),
    ("GPL-2.0", ["gnu general public license", "version 2"]),
    ("MPL-2.0", ["mozilla public license", "version 2.0"]),
    ("EPL-2.0", ["eclipse public license", "v 2.0"]),
    ("EPL-1.0", ["eclipse public license", "v 1.0"]),
    ("Apache-2.0", ["apache license", "version 2.0"]),
    ("BSD-3-Clause", ["redistribution and use in source and binary forms", "neither the name"]),
    ("BSD-2-Clause", ["redistribution and use in source and binary forms"]),
    ("MIT", ["permission is hereby granted, free of charge", "the above copyright notice and this permission notice"]),
    ("ISC", ["permission to use, copy, modify, and/or distribute this software for any purpose"]),
    ("Unlicense", ["this is free and unencumbered software released into the public domain"]),
]

# A file that names a license without containing its text, e.g. "Licensed under the MIT license".
_REFERENCE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("MIT", re.compile(r"\b(the )?mit licen[cs]e\b")),
    ("Apache-2.0", re.compile(r"\bapache licen[cs]e,? (version )?2\.0\b")),
]


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower())


def identify(text: str) -> str | None:
    """Return the SPDX id of the license whose text this is, or None."""
    t = _normalize(text)
    for spdx, phrases in _FINGERPRINTS:
        if all(p in t for p in phrases):
            if spdx == "BSD-2-Clause" and "neither the name" in t:
                continue
            if spdx in ("GPL-2.0", "GPL-3.0") and ("lesser general public" in t or "library general public" in t):
                continue
            return spdx
    for spdx, pat in _REFERENCE_PATTERNS:
        if pat.search(t):
            return spdx
    return None


def is_license_file(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return bool(LICENSE_NAME_RE.match(name))


def detect(files: dict[str, str]) -> list[str]:
    """``files`` maps root-level license file paths to their text. Returns sorted SPDX ids.

    LGPL projects ship the GPL text too (COPYING next to COPYING.LESSER); in that case the
    GPL entry is the base text of the LGPL, not a second license, and is dropped.
    """
    found = {spdx for text in files.values() if (spdx := identify(text))}
    if "LGPL-3.0" in found:
        found.discard("GPL-3.0")
    if "LGPL-2.1" in found or "LGPL-2.0" in found:
        found.discard("GPL-2.0")
    return sorted(found)


def matches_declared(detected: list[str], declared: str | None) -> bool | None:
    """Compare the jar's human-declared license with what was detected.

    None means it cannot be decided (nothing declared or nothing detected).
    """
    if not declared or not declared.strip() or not detected:
        return None
    d = _normalize(declared)
    return any(spdx.lower() in d or spdx.lower().split("-")[0] == d.split()[0] for spdx in detected)
