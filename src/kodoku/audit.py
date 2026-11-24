"""Append-only audit log as JSON lines, chained by hash so an edited, removed or reordered line shows.

Each line carries `seq` (1, 2, 3, ...) and `prev`, the SHA-256 of the previous line's exact bytes
(64 zeros for the first). `verify_chain` walks the file and reports the first line that breaks it.

Several processes may append to one file (the stdio gateway and `kodoku ask`), so every append
holds an exclusive OS lock on a side file while it reads the last line and writes the next one.

A hash chain shows tampering; it cannot stop someone who rewrites the whole file. Anchoring the
latest hash somewhere else (a commit, a ticket) closes that gap; `verify_chain` returns it for that.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

GENESIS = "0" * 64
LOCK_TIMEOUT_S = 10.0
TAIL_BYTES = 1 << 16


def line_hash(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


@contextmanager
def _exclusive(path: Path) -> Iterator[None]:
    lock_path = path.with_name(path.name + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    deadline = time.monotonic() + LOCK_TIMEOUT_S
    try:
        if os.name == "nt":
            import msvcrt
            while True:
                try:
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() > deadline:
                        raise TimeoutError(f"audit log {path} is locked by another process")
                    time.sleep(0.01)
            try:
                yield
            finally:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    if time.monotonic() > deadline:
                        raise TimeoutError(f"audit log {path} is locked by another process")
                    time.sleep(0.01)
            try:
                yield
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _last_line(path: Path) -> bytes | None:
    if not path.exists():
        return None
    size = path.stat().st_size
    with path.open("rb") as f:
        f.seek(max(0, size - TAIL_BYTES))
        tail = f.read()
        if size > TAIL_BYTES and tail.count(b"\n") < 2:  # one huge line: read it all
            f.seek(0)
            tail = f.read()
    lines = [x for x in tail.split(b"\n") if x.strip()]
    return lines[-1] if lines else None


def append(path: str | Path, record: dict) -> dict:
    """Append one record, adding `seq` and `prev`. Returns the record as written."""
    path = Path(path)
    if "seq" in record or "prev" in record:
        raise ValueError("seq and prev are set by the audit log")
    with _exclusive(path):
        if path.exists() and path.stat().st_size:
            with path.open("rb") as f:
                f.seek(-1, os.SEEK_END)
                if f.read(1) != b"\n":
                    raise ValueError(f"audit log {path} ends with an incomplete line; verify it first")
        last = _last_line(path)
        if last is None:
            seq, prev = 1, GENESIS
        else:
            try:
                seq = int(json.loads(last)["seq"]) + 1
            except (ValueError, KeyError, TypeError):
                raise ValueError(f"audit log {path} does not end with a chained line; verify it first")
            prev = line_hash(last)
        out = {"seq": seq, "prev": prev, **record}
        raw = json.dumps(out, ensure_ascii=False, sort_keys=True).encode("utf-8")
        with path.open("ab") as f:
            f.write(raw + b"\n")
            f.flush()
            os.fsync(f.fileno())
    return out


def verify_chain(path: str | Path) -> dict:
    """{"ok", "lines", "head", "first_bad_line", "reason"}; a missing file is an empty, valid log."""
    path = Path(path)
    if not path.exists():
        return {"ok": True, "lines": 0, "head": GENESIS, "first_bad_line": None, "reason": ""}
    data = path.read_bytes()
    if data and not data.endswith(b"\n"):
        n = data.count(b"\n") + 1
        return {"ok": False, "lines": n, "head": None, "first_bad_line": n, "reason": "last line is incomplete"}
    prev = GENESIS
    lines = data.split(b"\n")[:-1] if data else []
    for i, raw in enumerate(lines, start=1):
        try:
            rec = json.loads(raw)
        except ValueError:
            return _bad(len(lines), i, "not JSON")
        if not isinstance(rec, dict):
            return _bad(len(lines), i, "not a JSON object")
        if rec.get("seq") != i:
            return _bad(len(lines), i, f"seq is {rec.get('seq')!r}, expected {i}")
        if rec.get("prev") != prev:
            return _bad(len(lines), i, "prev does not match the line before (edited, removed or reordered)")
        prev = line_hash(raw)
    return {"ok": True, "lines": len(lines), "head": prev, "first_bad_line": None, "reason": ""}


def _bad(n: int, i: int, reason: str) -> dict:
    return {"ok": False, "lines": n, "head": None, "first_bad_line": i, "reason": reason}
