"""Drain: fetch each organ, read its license, inventory and index its code, scan its dependencies,
then send one assessor agent in to report what the organ did, with every claim checked.

Orchestration is a LangGraph graph. The run graph fans out one `Send` per organ (map), each organ
runs its own subgraph (inventory -> assess -> write), and a reducer collects the summaries (reduce).
No model routes anything: the graph's edges are code. A failure inside one organ becomes that
organ's `incomplete` dossier and never stops the others.
"""

from __future__ import annotations

import hashlib
import json
import operator
import subprocess
import traceback
from dataclasses import asdict
from datetime import datetime, timezone
from importlib import metadata, resources
from pathlib import Path
from typing import Annotated, Any, TypedDict

import jsonschema
from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

from . import deps, facts, license
from .agent import Budget
from .gitrepo import BlobReader, Git, GitError, TreeEntry
from .index import (
    BINARY_SNIFF_BYTES, MAX_FILE_BYTES, classify, excluded, index_source, is_minified, is_vendored, language_of,
)
from .jar import Organ, load_jar
from .llm import Model

ASSESSOR_PENDING = "assessor not run (no model configured): rules, entities and workflows are empty"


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
        "purpose": None,
        "rules": [], "entities": [], "workflows": [], "interfaces": [],
        "code_security": [], "obsolete": [], "open_questions": [],
        "rejected": [],
        "assessor": None,
    }


def _readable(entry: TreeEntry) -> bool:
    return entry.kind == "blob" and not entry.is_symlink and entry.path_ok and (entry.size or 0) <= MAX_FILE_BYTES


def _drain_core(organ: Organ, git: Git, scanner: str | None, history: bool = False,
                ) -> tuple[dict, list[dict], Path | None, list[TreeEntry]]:
    d = empty_dossier(organ)
    try:
        repo, sha = git.fetch(organ.repo, organ.commit)
    except GitError as e:
        d["status"] = "unreachable"
        d["status_reasons"].append(str(e))
        return d, [], None, []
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

        # Facts read from code with no model: data model, entry points, the organ's own tests.
        fx = facts.Facts()
        for e in entries:
            if (e.is_submodule or e.is_symlink or not e.path_ok or not _readable(e)
                    or excluded(e.path, organ.exclude) or not facts.kind_of(e.path)):
                continue
            if e.size is not None and e.size > facts.MAX_FACT_FILE:
                fx.skipped.append({"file": e.path, "reason": "too-large"})
                continue
            facts.extract(e.path, reader.read(e.oid), fx)
        facts.finish(fx)
        d["facts"] = fx.as_dict()

    try:
        if history:
            git.deepen(organ.repo, repo)
        d["facts"]["history"] = facts.history(git, repo, sha)
    except GitError as e:
        d["facts"]["history"] = {"available": False, "reason": f"git failed: {str(e)[:300]}"}
    d["facts"]["secrets"] = facts.secret_scan(facts.find_gitleaks(), repo, sha)
    if d["facts"]["secrets"]["findings"]:
        d["status_reasons"].append(f"{len(d['facts']['secrets']['findings'])} committed secrets found by gitleaks; "
                                   "treat them as leaked and never reuse them")
    d["stages_done"].append("facts")

    d["dependencies"] = deps.scan(manifests, scanner)
    outcome = d["dependencies"]["outcome"]
    if outcome in ("scanned", "no-manifests", "no-packages"):
        d["stages_done"].append("deps")
    if outcome in ("scanner-missing", "scanner-error"):
        d["status_reasons"].append(f"dependency scan failed: {d['dependencies'].get('detail', outcome)}")
    elif outcome == "no-manifests":
        d["status_reasons"].append("no dependency manifests found; bundled libraries are not scanned")
    return d, files, repo, entries


def drain_organ(organ: Organ, git: Git, scanner: str | None, history: bool = False) -> tuple[dict, list[dict]]:
    """Deterministic stages only. Returns (dossier, index entries). Never raises for problems with the organ."""
    d, files, _, _ = _drain_core(organ, git, scanner, history)
    if d["status"] != "unreachable":
        d["status_reasons"].append(ASSESSOR_PENDING)
    return d, files


def settle_status(d: dict) -> None:
    """`complete` only when every stage ran and nothing is missing that a reviewer must look at."""
    if d["status"] == "unreachable":
        return
    a = d["assessor"]
    blocking = [
        a is None or a["outcome"] != "submitted",
        "deps" not in d["stages_done"],
        bool(d["inventory"]["submodules"]),
        not d["license"]["detected"],
        d["license"]["matches_declared"] is False,
        d["inventory"]["files_indexed"] == 0,
        any(r.startswith("internal error") for r in d["status_reasons"]),
    ]
    d["status"] = "incomplete" if any(blocking) else "complete"


# --- rendering -----------------------------------------------------------------------------

def _cite(s: dict) -> str:
    return f"`{s['file']}:{s['lines'][0]}-{s['lines'][1]}`"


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
    ]
    if d.get("purpose"):
        lines += ["", "## What it did", d["purpose"]]
    lines += [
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
    fx = d.get("facts")
    if fx:
        kinds: dict[str, int] = {}
        for i in fx["interfaces"]:
            kinds[i["kind"]] = kinds.get(i["kind"], 0) + 1
        real = [e for e in fx["entities"] if not e.get("in_test_file")]
        h = fx.get("history", {})
        lines += ["", "## Facts read from code (no model)",
                  f"- Entities: {len(real)} ({', '.join(sorted({e['source'] for e in real})) or 'none'}), "
                  f"fields: {sum(len(e['fields']) for e in real)}",
                  f"- Entry points: " + (", ".join(f"{k} {v}" for k, v in sorted(kinds.items())) or "none"),
                  f"- The organ's own tests: {sum(len(t['tests']) for t in fx['old_tests'])} "
                  f"in {len(fx['old_tests'])} files",
                  "- History: " + (f"{h['commits']} commits, {h['contributors']} contributors, "
                                   f"last {h['last_commit']}" if h.get("available") else h.get("reason", "not read"))]
        lines += [f"- Not read by this extractor, so a zero above does not mean none: {', '.join(fx.get('not_read', []))}",
                  f"- Distinct entity names: {len({(e['source'], e['name'].lower()) for e in real})}; "
                  f"items that could not be read: {len(fx['skipped'])}"]
        model = fx.get("data_model", [])
        lines += [f"- Data model after linking files and replaying migrations: {len(model)} entities, "
                  f"{sum(len(e['fields']) for e in model)} fields",
                  f"- Validation rules stated in code: {len(fx.get('rules', []))}"]
        for e in (model or real)[:40]:
            req = [f["name"] for f in e["fields"] if f.get("required")]
            lines.append(f"  - {e['name']} ({e['source']}, {e['file']}:{e['line']}): {len(e['fields'])} fields"
                         + (f", required: {', '.join(req[:12])}" if req else ""))

    def section(title: str, rows: list[dict], fmt) -> None:
        if rows:
            lines.extend(["", f"## {title}"] + [fmt(r) for r in rows])

    section("Rules", d["rules"], lambda r: f"- **{r['id']}** ({r['confidence']}): {r['ears']} "
                                           f"[{', '.join(_cite(s) for s in r['sources'])}]")
    section("Entities", d["entities"], lambda r: f"- **{r['id']} {r['name']}**: "
                                                 f"{', '.join(f['name'] + ' ' + f['type'] for f in r['fields'])}")
    section("Workflows", d["workflows"], lambda r: f"- **{r['id']} {r['name']}**: {r['trigger']} -> "
                                                   f"{' -> '.join(r['steps'])} -> {r['outcome']}")
    section("Interfaces", d["interfaces"], lambda r: f"- **{r['id']}** {r['kind']}: {r['detail']}")
    section("Security problems in the code", d["code_security"],
            lambda r: f"- **{r['id']}** ({r['severity']}): {r['problem']} [{', '.join(_cite(s) for s in r['sources'])}]")
    section("Obsolete", d["obsolete"], lambda r: f"- **{r['id']} {r['what']}**: {r['why']}")
    section("Open questions", d["open_questions"], lambda r: f"- **{r['id']}** {r['question']} ({r['why_unresolved']})")
    if d["rejected"]:
        lines += ["", "## Rejected claims", f"{len(d['rejected'])} claims failed the source check; see dossier.json."]
    lines += ["", "## Open items"] + [f"- {r}" for r in d["status_reasons"]]
    return "\n".join(lines) + "\n"


def render_requirements(d: dict) -> str:
    """Kiro-style requirements recovered from the organ, one per verified rule, for Burn."""
    out = [f"# {d['organ']}: recovered requirements", "",
           f"Recovered by Kodoku Drain from {d['repo']} at commit `{d['commit']}`. Every requirement cites the "
           "code it came from. Confidence: high = code and a test agree, medium = code only, low = docs only.", ""]
    for n, r in enumerate(d["rules"], 1):
        out += [f"## Requirement {n}: {r['id']}", "", f"1. {r['ears']}", "",
                f"_Confidence: {r['confidence']}. Sources: {', '.join(_cite(s) for s in r['sources'])}_", ""]
    return "\n".join(out)


def _tool_versions(scanner: str | None, model: Model | None) -> dict:
    v = {"kodoku": metadata.version("kodoku")}
    for pkg in ("tree-sitter", "tree-sitter-python", "tree-sitter-php", "tree-sitter-java",
                "tree-sitter-javascript", "tree-sitter-ruby", "langgraph"):
        v[pkg] = metadata.version(pkg)
    try:
        v["git"] = subprocess.run(["git", "--version"], capture_output=True, text=True, timeout=30).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        v["git"] = None
    v["osv-scanner"] = deps.scanner_version(scanner) if scanner else None
    v["model"] = f"{model.provider}:{model.name}" if model else None
    return v


def _write_json(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


# --- graph ---------------------------------------------------------------------------------

class RunState(TypedDict):
    organs: list
    results: Annotated[list, operator.add]


class OrganState(TypedDict, total=False):
    organ: Any
    dossier: dict
    files: list
    repo: Any
    entries: list
    results: Annotated[list, operator.add]


def build_graph(git: Git, scanner: str | None, model: Model | None, out: Path, cache_dir: Path,
                budget: Budget = Budget(), history: bool = False):
    from .assessor import assess
    from .organ_tools import OrganView

    validator = jsonschema.Draft202012Validator(_dossier_schema())

    def fail(state: OrganState, where: str, e: Exception) -> dict:
        d = state.get("dossier") or empty_dossier(state["organ"])
        d["status_reasons"].append(f"internal error in {where}: {type(e).__name__}: {e}")
        d["status_reasons"].append(traceback.format_exc(limit=3).strip().splitlines()[-1])
        return {"dossier": d}

    def inventory(state: OrganState) -> dict:
        try:
            d, files, repo, entries = _drain_core(state["organ"], git, scanner, history)
            return {"dossier": d, "files": files, "repo": repo, "entries": entries}
        except Exception as e:  # noqa: BLE001
            return fail(state, "inventory", e) | {"files": [], "repo": None, "entries": []}

    def after_inventory(state: OrganState) -> str:
        if model is None or state.get("repo") is None or state["dossier"]["status"] == "unreachable":
            return "write"
        return "assess"

    def assess_node(state: OrganState) -> dict:
        organ, d = state["organ"], state["dossier"]
        try:
            with BlobReader(git, state["repo"]) as reader:
                view = OrganView(organ.id, d["commit"], state["entries"], reader, state["files"], organ.exclude)
                a = assess(view, d, model, cache_dir, budget, organ.exclude)
            d["assessor"] = a.meta
            if a.submitted:
                d.update(a.items)
                d["purpose"] = a.purpose
                d["rejected"] = a.rejected
                d["stages_done"] += ["assess", "verify"]
                if a.rejected:
                    d["status_reasons"].append(f"{len(a.rejected)} assessor claims failed the source check "
                                               "and were left out (listed under rejected)")
            else:
                d["status_reasons"].append(f"assessor did not submit findings ({a.meta['outcome']}): {a.meta['detail']}")
            return {"dossier": d}
        except Exception as e:  # noqa: BLE001
            r = fail(state, "assess", e)
            r["dossier"]["assessor"] = r["dossier"]["assessor"] or {
                "provider": model.provider, "model": model.name, "settings": dict(model.settings),
                "prompt_sha256": "0" * 64, "outcome": "error", "detail": str(e)[:500], "rounds": 0,
                "turns": 0, "tool_calls": 0, "usage": {}, "cached": False}
            return r

    def write(state: OrganState) -> dict:
        organ, d = state["organ"], state["dossier"]
        if model is None and d["status"] != "unreachable" and ASSESSOR_PENDING not in d["status_reasons"]:
            d["status_reasons"].append(ASSESSOR_PENDING)
        settle_status(d)
        errors = sorted(validator.iter_errors(d), key=str)
        if errors:
            raise RuntimeError(f"dossier for {organ.id} breaks the schema at "
                               f"{list(errors[0].absolute_path)}: {errors[0].message}")
        organ_dir = out / organ.id
        organ_dir.mkdir()
        _write_json(organ_dir / "dossier.json", d)
        _write_json(organ_dir / "index.json", {"organ": organ.id, "commit": d["commit"], "files": state.get("files", [])})
        (organ_dir / "dossier.md").write_text(render_markdown(d), encoding="utf-8")
        if d["rules"]:
            (organ_dir / "requirements.md").write_text(render_requirements(d), encoding="utf-8")
        return {"results": [{"id": organ.id, "status": d["status"], "commit": d["commit"],
                             "rules": len(d["rules"]), "rejected": len(d["rejected"])}]}

    og = StateGraph(OrganState)
    og.add_node("inventory", inventory)
    og.add_node("assess", assess_node)
    og.add_node("write", write)
    og.add_edge(START, "inventory")
    og.add_conditional_edges("inventory", after_inventory, ["assess", "write"])
    og.add_edge("assess", "write")
    og.add_edge("write", END)
    organ_graph = og.compile()

    def fan_out(state: RunState) -> list[Send]:
        return [Send("organ", {"organ": o, "results": []}) for o in state["organs"]]

    rg = StateGraph(RunState)
    rg.add_node("organ", organ_graph)
    rg.add_conditional_edges(START, fan_out, ["organ"])
    rg.add_edge("organ", END)
    return rg.compile()


def run_drain(jar_path: str | Path, out_root: str | Path = "runs", cache_dir: str | Path = ".kodoku-cache",
              workers: int = 4, allow_file: bool = False, scanner: str | None = None,
              model: Model | None = None, budget: Budget = Budget(), history: bool = False) -> Path:
    jar = load_jar(jar_path, allow_file=allow_file)
    git = Git(Path(cache_dir), allow_file=allow_file)
    scanner = deps.find_scanner(scanner)

    started = datetime.now(timezone.utc)
    run_id = started.strftime("%Y%m%dT%H%M%SZ")
    out = Path(out_root) / run_id
    n = 1
    while out.exists():
        n += 1
        out = Path(out_root) / f"{run_id}-{n}"
    out.mkdir(parents=True)

    graph = build_graph(git, scanner, model, out, Path(cache_dir), budget, history)
    final = graph.invoke({"organs": list(jar.organs), "results": []},
                         config={"max_concurrency": max(1, workers), "recursion_limit": 50})
    order = {o.id: i for i, o in enumerate(jar.organs)}
    organs = sorted(final["results"], key=lambda r: order[r["id"]])

    _write_json(out / "run.json", {
        "run_id": out.name,
        "started": started.isoformat(),
        "finished": datetime.now(timezone.utc).isoformat(),
        "jar": str(jar_path),
        "jar_sha256": hashlib.sha256(Path(jar_path).read_bytes()).hexdigest(),
        "field": jar.field,
        "tools": _tool_versions(scanner, model),
        "organs": organs,
    })
    return out
