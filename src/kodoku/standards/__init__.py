"""Field lists of the crisis-data standards, read from the publishers' own documents.

Each file names its source and that document's SHA-256. HXL is included for reading old data only:
OCHA retired it on 2026-01-31.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).parent


@lru_cache(maxsize=1)
def load() -> dict[str, dict]:
    docs = (json.loads(p.read_text(encoding="utf-8")) for p in sorted(HERE.glob("*.json")))
    return {d["id"]: d for d in docs}


def field_refs() -> set[str]:
    """Every field as `<standard>:<record>.<field>`."""
    return {f"{sid}:{rec}.{name}" for sid, s in load().items() for rec, fs in s["records"].items() for name in fs}


def menu() -> dict[str, list[str]]:
    """What the Judge is shown: `<standard>:<record>` to field names, retired standards left out."""
    return {f"{sid}:{rec}": list(fs) for sid, s in load().items() if s["status"] == "current"
            for rec, fs in s["records"].items()}
