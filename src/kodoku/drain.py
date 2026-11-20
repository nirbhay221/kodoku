"""Drain, deterministic part: fetch each organ, read its license, inventory and index its
code, and scan its dependencies. The assessor agent builds on this output."""

from __future__ import annotations

import hashlib
import json
import subprocess
import traceback
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import datetime, timezone
from importlib import metadata, resources
from pathlib import Path

import jsonschema

from . import deps, license
from .gitrepo import BlobReader, Git, GitError, TreeEntry
from .index import (
    BINARY_SNIFF_BYTES, MAX_FILE_BYTES, classify, index_source, is_minified, is_vendored, language_of,
)
from .jar import Organ, load_jar

ASSESSOR_PENDING = "assessor not run yet: rules, entities and workflows are empty"


def _dossier_schema() -> dict:
    return json.loads(resources.files("kodoku").joinpath("schemas/dossier.schema.json").read_text("utf-8"))


def empty_dossier(organ: Organ) -> dict:
    return {
        "schema_version": 1,
        "organ": organ.id,
        "repo": organ.repo,
        "status": "incomplete",
        "status_reasons": [],
        "stages_done": [],
        "commit": None,
        "license": {"detected": [], "files": [], "other_license_files": [],
                    "declared_in_jar": organ.license, "matches_declared": None},
        "inventory": {"files_total": 0, "files_indexed": 0, "by_language": {}, "parse_error_files": 0,
                      "definitions": 0, "symlinks": [], "submodules": []},
        "not_analyzed": [],
        "dependencies": {"scanner": None, "outcome": "no-manifests", "manifests": [], "packages": []},
        "rules": [], "entities": [], "workflows": [], "interfaces": [],
        "code_security": [], "obsolete": [], "open_questions": [],
    }


def _readable(entry: TreeEntry) -> bool:
    return entry.kind == "blob" and not entry.is_symlink and entry.path_ok and (entry.size or 0) <= MAX_FILE_BYTES


def drain_organ(organ: Organ, git: Git, scanner: str | None) -> tuple[dict, list[dict]]:
    """Returns (dossier, index entries). Never raises for problems with the organ itself."""
    d = empty_dossier(organ)
    try:
        repo, sha = git.fetch(organ.repo, organ.commit)
    except GitError as e:
        d["status"] = "unreachable"
        d["status_reasons"].append(str(e))
        return d, []
    d["commit"] = sha
    d["stages_done"].append("fetch")
    entries = git.ls_tree(repo, sha)
    files: list[dict] = []

    with BlobReader(git, repo) as reader:
        # License: root-level files are the organ's own; deeper ones are usually vendored code.
        root_texts = {}
        for e in entries:
            if license.is_license_file(e.path) and _readable(e):
                if "/" in e.path:
                    d["license"]["other_license_files"].append(e.path)
                else:
                    root_texts[e.path] = reader.read(e.oid).decode("utf-8", "replace")
        d["license"]["files"] = sorted(root_texts)
        d["license"]["detected"] = license.detect(root_texts)
        d["license"]["matches_declared"] = license.matches_declared(d["license"]["detected"], organ.license)
        if not root_texts:
            d["status_reasons"].append("no license file at the repository root")
        elif not d["license"]["detected"]:
            d["status_reasons"].append("license file present but not recognized; review it by hand")
        if d["license"]["matches_declared"] is False:
            d["status_reasons"].append(
                f"license in jar ({organ.license}) does not match detected {d['license']['detected']}"
            )
        d["stages_done"].append("license")

        inv = d["inventory"]
        manifests: dict[str, bytes] = {}
        for e in entries:
            if e.is_submodule:
                inv["submodules"].append(e.path)
                continue
            inv["files_total"] += 1
            if e.is_symlink:
                inv["symlinks"].append(e.path)
                continue
            reason = classify(e, organ.exclude)
            if (
                deps.is_manifest(e.path) and _readable(e)
                and reason != "excluded-by-jar" and not is_vendored(e.path)
            ):
                manifests[e.path] = reader.read(e.oid)
            if reason:
                d["not_analyzed"].append({"file": e.path, "reason": reason})
                continue
            data = reader.read(e.oid)
            lang = language_of(e.path)
            assert lang is not None
            if b"\0" in data[:BINARY_SNIFF_BYTES]:
                d["not_analyzed"].append({"file": e.path, "reason": "binary"})
                continue
            if lang == "javascript" and is_minified(e.path, data):
                d["not_analyzed"].append({"file": e.path, "reason": "minified"})
                continue
            try:
                fi = index_source(e.path, lang, data)
            except Exception:  # noqa: BLE001 - one bad file must not sink the organ
                d["not_analyzed"].append({"file": e.path, "reason": "parser-failed"})
                continue
            files.append(asdict(fi))
            inv["files_indexed"] += 1
            inv["by_language"][lang] = inv["by_language"].get(lang, 0) + 1
            inv["parse_error_files"] += int(fi.parse_errors)
            inv["definitions"] += len(fi.definitions)
        d["stages_done"] += ["inventory", "index"]
        if inv["submodules"]:
            d["status_reasons"].append(
                f"{len(inv['submodules'])} git submodules were not fetched, so code inside them is missing "
                f"from this dossier; add them to the jar as their own organs if they matter: "
                + ", ".join(inv["submodules"])
            )
        if inv["files_indexed"] == 0:
            d["status_reasons"].append("no source files in a supported language were indexed")

    d["dependencies"] = deps.scan(manifests, scanner)
    outcome = d["dependencies"]["outcome"]
    if outcome in ("scanned", "no-manifests", "no-packages"):
        d["stages_done"].append("deps")
    if outcome in ("scanner-missing", "scanner-error"):
        d["status_reasons"].append(f"dependency scan failed: {d['dependencies'].get('detail', outcome)}")
    elif outcome == "no-manifests":
        d["status_reasons"].append("no dependency manifests found; bundled libraries are not scanned")
    d["status_reasons"].append(ASSESSOR_PENDING)
    return d, files


def _tool_versions(scanner: str | None) -> dict:
    v = {"kodoku": metadata.version("kodoku")}
    for pkg in ("tree-sitter", "tree-sitter-python", "tree-sitter-php", "tree-sitter-java",
                "tree-sitter-javascript", "tree-sitter-ruby"):
        v[pkg] = metadata.version(pkg)
    try:
        v["git"] = subprocess.run(["git", "--version"], capture_output=True, text=True, timeout=30).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        v["git"] = None
    v["osv-scanner"] = deps.scanner_version(scanner) if scanner else None
    return v


def _write_json(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


def render_markdown(d: dict) -> str:
    lic = d["license"]
    inv = d["inventory"]
    dep = d["dependencies"]
    vulnerable = [p for p in dep["packages"] if p["vulns"]]
    lines = [
        f"# {d['organ']}",
        "",
        f"- Repo: {d['repo']}",
        f"- Commit: `{d['commit']}`" if d["commit"] else "- Commit: none (unreachable)",
        f"- Status: **{d['status']}**",
        f"- License detected: {', '.join(lic['detected']) or 'none'} (files: {', '.join(lic['files']) or 'none'})",
        f"- License in jar: {lic['declared_in_jar'] or 'not stated'}",
        "",
        "## Code",
        f"- Files: {inv['files_total']}, indexed: {inv['files_indexed']}, with parse errors: {inv['parse_error_files']}",
        f"- By language: {', '.join(f'{k} {v}' for k, v in sorted(inv['by_language'].items())) or 'none'}",
        f"- Definitions found: {inv['definitions']}",
        f"- Not analyzed: {len(d['not_analyzed'])} files",
        "",
        "## Dependencies",
        f"- Outcome: {dep['outcome']}" + (f" ({dep['detail']})" if dep.get("detail") else ""),
        f"- Manifests: {', '.join(dep['manifests']) or 'none'}",
        f"- Packages: {len(dep['packages'])}, with known vulnerabilities: {len(vulnerable)}",
    ]
    for p in vulnerable:
        lines.append(f"  - {p['ecosystem']} {p['name']} {p['version'] or '(no version)'}: {len(p['vulns'])} ({p['source']})")
    lines += ["", "## Open items"] + [f"- {r}" for r in d["status_reasons"]]
    return "\n".join(lines) + "\n"


def run_drain(jar_path: str | Path, out_root: str | Path = "runs", cache_dir: str | Path = ".kodoku-cache",
              workers: int = 4, allow_file: bool = False, scanner: str | None = None) -> Path:
    jar = load_jar(jar_path, allow_file=allow_file)
    git = Git(Path(cache_dir), allow_file=allow_file)
    scanner = deps.find_scanner(scanner)
    validator = jsonschema.Draft202012Validator(_dossier_schema())

    started = datetime.now(timezone.utc)
    run_id = started.strftime("%Y%m%dT%H%M%SZ")
    out = Path(out_root) / run_id
    n = 1
    while out.exists():
        n += 1
        out = Path(out_root) / f"{run_id}-{n}"
    out.mkdir(parents=True)

    def work(organ: Organ) -> dict:
        try:
            dossier, files = drain_organ(organ, git, scanner)
        except Exception as e:  # noqa: BLE001 - record the failure, keep the other organs going
            dossier, files = empty_dossier(organ), []
            dossier["status_reasons"].append(f"internal error: {type(e).__name__}: {e}")
            dossier["status_reasons"].append(traceback.format_exc(limit=3).strip().splitlines()[-1])
        errors = sorted(validator.iter_errors(dossier), key=str)
        if errors:
            raise RuntimeError(f"dossier for {organ.id} breaks the schema: {errors[0].message}")
        organ_dir = out / organ.id
        organ_dir.mkdir()
        _write_json(organ_dir / "dossier.json", dossier)
        _write_json(organ_dir / "index.json", {"organ": organ.id, "commit": dossier["commit"], "files": files})
        (organ_dir / "dossier.md").write_text(render_markdown(dossier), encoding="utf-8")
        return {"id": organ.id, "status": dossier["status"], "commit": dossier["commit"]}

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        organs = list(pool.map(work, jar.organs))

    _write_json(out / "run.json", {
        "run_id": out.name,
        "started": started.isoformat(),
        "finished": datetime.now(timezone.utc).isoformat(),
        "jar": str(jar_path),
        "jar_sha256": hashlib.sha256(Path(jar_path).read_bytes()).hexdigest(),
        "field": jar.field,
        "tools": _tool_versions(scanner),
        "organs": organs,
    })
    return out
