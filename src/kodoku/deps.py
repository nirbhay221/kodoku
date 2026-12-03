"""Scan an organ's dependency manifests with OSV-Scanner.

Only manifest and lock files are copied out of git, into a throwaway sandbox laid out by
directory number, so no file name from the organ ever becomes a path on this machine.
OSV-Scanner only parses them: transitive resolution and call analysis are switched off,
so nothing from the organ is built or executed.
"""

from __future__ import annotations

import fnmatch
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

MANIFEST_PATTERNS = (
    "requirements*.txt", "pipfile.lock", "poetry.lock", "pdm.lock", "uv.lock", "pylock.toml",
    "package.json", "package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml", "bun.lock",
    "composer.json", "composer.lock",
    "gemfile.lock", "gems.locked",
    "pom.xml", "gradle.lockfile", "buildscript-gradle.lockfile", "verification-metadata.xml",
    "go.mod", "cargo.lock", "mix.lock", "pubspec.lock", "packages.lock.json", "renv.lock", "conan.lock",
)
OSV_FLAGS = ["scan", "source", "-r", "--format", "json", "--all-packages", "--no-resolve", "--no-call-analysis=go"]


def is_manifest(path: str) -> bool:
    name = path.rsplit("/", 1)[-1].lower()
    return any(fnmatch.fnmatchcase(name, p) for p in MANIFEST_PATTERNS)


def find_scanner(explicit: str | None = None) -> str | None:
    """An explicit path or command name is used only if it exists; it never falls back to another
    scanner, so a typo cannot silently swap the tool."""
    explicit = explicit or os.environ.get("KODOKU_OSV_SCANNER")
    if explicit:
        return explicit if Path(explicit).is_file() else shutil.which(explicit)
    root = Path(__file__).resolve().parents[2] / ".tools"
    candidates = [str(root / "osv-scanner.exe"), str(root / "osv-scanner")]
    for c in candidates:
        if c and Path(c).is_file():
            return c
    return shutil.which("osv-scanner")


def scanner_version(scanner: str) -> str | None:
    try:
        out = subprocess.run([scanner, "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    for line in out.splitlines():
        if line.startswith("osv-scanner version:"):
            return line.split(":", 1)[1].strip()
    return None


def scan(manifests: dict[str, bytes], scanner: str | None, timeout: int = 600) -> dict:
    """``manifests`` maps manifest paths inside the organ to their bytes."""
    result = {"scanner": None, "outcome": "no-manifests", "manifests": sorted(manifests), "packages": []}
    if not manifests:
        return result
    if not scanner:
        result.update(outcome="scanner-missing", detail="osv-scanner not found")
        return result
    result["scanner"] = f"osv-scanner {scanner_version(scanner) or 'unknown'}"

    skipped = []
    with tempfile.TemporaryDirectory(prefix="kodoku-deps-") as tmp:
        sandbox = Path(tmp)
        back: dict[str, str] = {}  # sandbox relative path -> organ path
        slots: dict[str, list[tuple[int, set[str]]]] = {}  # organ dir -> [(slot, lowercase names used)]
        next_slot = 0
        for path in sorted(manifests):
            parent, _, name = path.rpartition("/")
            if any(c in name for c in '<>:"\\|?*') or any(ord(c) < 32 for c in name) or name.endswith((" ", ".")):
                skipped.append(path)
                continue
            # Names differing only by case would collide on Windows: give them their own slot.
            for slot, used in slots.setdefault(parent, []):
                if name.lower() not in used:
                    break
            else:
                slot, used = next_slot, set()
                next_slot += 1
                slots[parent].append((slot, used))
            used.add(name.lower())
            (sandbox / str(slot)).mkdir(exist_ok=True)
            (sandbox / str(slot) / name).write_bytes(manifests[path])
            back[f"{slot}/{name}"] = path
        skip_note = ("; skipped manifests with names this system cannot store: " + ", ".join(skipped)) if skipped else ""
        if not back:
            result.update(outcome="no-packages", detail=skip_note.lstrip("; "))
            return result
        try:
            p = subprocess.run(
                [scanner, *OSV_FLAGS, str(sandbox)], capture_output=True, timeout=timeout,
                stdin=subprocess.DEVNULL, check=False,
            )
        except subprocess.TimeoutExpired:
            result.update(outcome="scanner-error", detail=f"timed out after {timeout}s{skip_note}")
            return result
        except OSError as e:
            result.update(outcome="scanner-error", detail=f"{e}{skip_note}")
            return result

        if p.returncode == 128:
            result.update(outcome="no-packages", detail=f"manifests found but no packages could be read from them{skip_note}")
            return result
        if p.returncode not in (0, 1):
            err = p.stderr.decode("utf-8", "replace").strip().splitlines()
            result.update(outcome="scanner-error", detail=f"exit {p.returncode}: {err[-1] if err else ''}{skip_note}")
            return result
        try:
            data = json.loads(p.stdout)
        except json.JSONDecodeError as e:
            result.update(outcome="scanner-error", detail=f"unreadable JSON output: {e}{skip_note}")
            return result

    result["outcome"] = "scanned"
    if skip_note:
        result["detail"] = skip_note.lstrip("; ")
    result["packages"] = parse_output(data, sandbox, back)
    return result


def _organ_path(source_path: str, sandbox: Path, back: dict[str, str]) -> str:
    norm = source_path.replace("\\", "/")
    root = str(sandbox).replace("\\", "/").rstrip("/") + "/"
    rel = norm[len(root):] if norm.lower().startswith(root.lower()) else norm
    return back.get(rel, rel)


def parse_output(data: dict, sandbox: Path, back: dict[str, str]) -> list[dict]:
    packages = {}
    for res in data.get("results") or []:
        source = _organ_path((res.get("source") or {}).get("path", ""), sandbox, back)
        for pkg in res.get("packages") or []:
            info = pkg.get("package") or {}
            severity = {}
            for g in pkg.get("groups") or []:
                for vid in g.get("ids") or []:
                    if g.get("max_severity"):
                        severity[vid] = str(g["max_severity"])
            vulns = []
            for v in pkg.get("vulnerabilities") or []:
                entry = {"id": v.get("id", ""), "aliases": sorted(v.get("aliases") or [])}
                if v.get("summary"):
                    entry["summary"] = v["summary"]
                if entry["id"] in severity:
                    entry["max_severity"] = severity[entry["id"]]
                vulns.append(entry)
            key = (source, info.get("ecosystem", ""), info.get("name", ""), info.get("version", ""))
            packages[key] = {
                "name": key[2], "version": key[3], "ecosystem": key[1], "source": source,
                "vulns": sorted(vulns, key=lambda x: x["id"]),
            }
    return [packages[k] for k in sorted(packages)]
