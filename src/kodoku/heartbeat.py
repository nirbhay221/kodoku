"""Heartbeat: keep the raised app alive after the revival. No model, no cost.

Each beat checks, for every raised target:
1. the lock: contract, implementation and tests still match what passed Burn;
2. the spec tests still pass in today's environment (dependencies drift even when code does not);
3. the MCP protocol the target was raised under is still the one the installed SDK speaks.
And for the app as a whole:
4. the Python packages installed right now, scanned with OSV-Scanner for known vulnerabilities;
5. every link of the approved plan: the linked targets can still hand records to each other (links.py).
The beat is written to `heartbeat/<time>.json`; any problem makes the beat fail.

`write_ci` adds the same beat to GitHub Actions, plus OSV-Scanner's reusable workflow and a Renovate
config, with every action pinned to a full commit SHA (OpenSSF Scorecard's Pinned-Dependencies check).
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from .burn import contract_check, run_tests
from .raising import verify_lock

# Looked up with `gh api repos/<repo>/releases/latest` on 2026-11-21. Renovate keeps them current.
PINS = {
    "actions/checkout": ("3d3c42e5aac5ba805825da76410c181273ba90b1", "v7.0.1"),
    "actions/setup-python": ("6d4fd22b20465ccc0f7354476588e8df7c9ca0e0", "v7.1.0"),
    "google/osv-scanner-action": ("32d3cd482bdadfb38b186c0ad1b031902d55d932", "v2.7.1"),
}


def check_target(folder: Path, approved: str | None = None) -> dict:
    import mcp_types
    from .fuse import PLAN_MISMATCH, plan_matches
    ok, why = verify_lock(folder)
    if ok is not None and not plan_matches(ok, approved):  # the same rule the gateway serves by
        ok, why = None, PLAN_MISMATCH
    if ok is None:
        return {"target": folder.name, "ok": False, "problems": [why]}
    problems = []
    impl = (folder / "impl.py").read_text(encoding="utf-8")
    tests = (folder / "test_organ.py").read_text(encoding="utf-8")
    r = run_tests(ok["contract"], impl, tests)
    if not r.ok:
        problems.append(f"spec tests did not run: {r.detail[-500:]}")
    else:
        bad = sorted(n for n, passed in r.tests.items() if not passed)
        if bad:
            problems.append(f"spec tests fail today: {', '.join(bad)}")
    # Kodoku's own checks grow stricter; a part raised before must still keep its contract by today's checks
    broken = contract_check(ok["contract"], impl)
    if broken:
        problems.append(f"breaks its contract by today's checks: {'; '.join(broken)[:600]}")
    now = getattr(mcp_types, "LATEST_PROTOCOL_VERSION", "unknown")
    if ok["lock"].get("mcp_protocol") != now:
        problems.append(f"raised under MCP {ok['lock'].get('mcp_protocol')}, the SDK now speaks {now}: re-run Burn "
                        "and re-check the gateway")
    return {"target": folder.name, "ok": not problems, "problems": problems}


def scan_environment(scanner: str | None) -> dict:
    if not scanner:
        return {"ok": False, "outcome": "not-run", "detail": "OSV-Scanner not found", "vulnerabilities": []}
    frozen = subprocess.run([sys.executable, "-m", "pip", "freeze", "--exclude-editable"], capture_output=True,
                            text=True, encoding="utf-8", errors="replace", timeout=120)
    if frozen.returncode != 0:
        return {"ok": False, "outcome": "error", "detail": frozen.stderr[-500:], "vulnerabilities": []}
    with tempfile.TemporaryDirectory(prefix="kodoku-beat-") as tmp:
        req = Path(tmp) / "requirements.txt"
        req.write_text("\n".join(l for l in frozen.stdout.splitlines() if "==" in l) + "\n", encoding="utf-8")
        # the frozen list already pins every package; resolving it again fails on platform-only ones (pywin32)
        p = subprocess.run([scanner, "scan", "source", "--format", "json", "--no-resolve", "-L", str(req)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600, stdin=subprocess.DEVNULL)
    # OSV-Scanner exits 0 when clean and 1 when it found vulnerabilities; anything else is an error.
    if p.returncode not in (0, 1):
        return {"ok": False, "outcome": "error", "detail": (p.stderr or p.stdout)[-500:], "vulnerabilities": []}
    try:
        data = json.loads(p.stdout or "{}")
    except ValueError:
        return {"ok": False, "outcome": "error", "detail": "unreadable scanner output", "vulnerabilities": []}
    vulns = sorted({(pk["package"]["name"], pk["package"]["version"], v["id"])
                    for res in data.get("results") or [] for pk in res.get("packages") or []
                    for v in pk.get("vulnerabilities") or []})
    return {"ok": not vulns, "outcome": "scanned", "detail": "",
            "vulnerabilities": [{"package": n, "version": ver, "id": i} for n, ver, i in vulns]}


def check_links_beat(run_dir: Path, samples: int = 20) -> dict:
    """Every link checked again: a dependency upgrade or an edit to one end must not quietly break the
    hand-off between two parts. A run without an approved plan has no links to check."""
    if not (run_dir / "judge" / "plan.json").is_file():
        return {"ok": True, "outcome": "skipped", "detail": "no plan in this run", "links": []}
    from .judge import JudgeError
    from .links import check_links
    try:
        rep = check_links(run_dir, samples=samples)
    except JudgeError as e:
        return {"ok": False, "outcome": "error", "detail": str(e), "links": []}
    return {"ok": rep["ok"], "outcome": "checked", "detail": "", "links": rep["links"]}


def beat(run_dir: str | Path, scanner: str | None, scan: bool = True) -> dict:
    run_dir = Path(run_dir)
    raise_dir = run_dir / "raise"
    if not raise_dir.is_dir():
        raise FileNotFoundError(f"nothing raised in {run_dir}")
    from .fuse import approved_plan_sha
    approved = approved_plan_sha(run_dir)
    targets = [check_target(f, approved) for f in sorted(p for p in raise_dir.iterdir() if p.is_dir())]
    env = (scan_environment(scanner) if scan else
           {"ok": True, "outcome": "skipped", "detail": "", "vulnerabilities": []})
    from .audit import verify_chain
    chain = verify_chain(run_dir / "live" / "audit.jsonl")
    links = check_links_beat(run_dir)
    report = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "run": run_dir.name,
              "ok": bool(targets) and all(t["ok"] for t in targets) and env["ok"] and chain["ok"] and links["ok"],
              "targets": targets, "environment": env, "links": links, "audit": chain}
    out = run_dir / "heartbeat"
    out.mkdir(exist_ok=True)
    (out / (report["at"].replace(":", "") + ".json")).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def _pin(repo: str) -> str:
    sha, tag = PINS[repo]
    return f"{repo}@{sha} # {tag}"


def ci_workflow(run_path: str) -> str:
    osv_sha, osv_tag = PINS["google/osv-scanner-action"]
    return f"""name: heartbeat
on:
  schedule:
    - cron: "17 6 * * *"
  pull_request:
  workflow_dispatch:
permissions:
  contents: read
jobs:
  beat:
    runs-on: ubuntu-latest
    steps:
      - uses: {_pin("actions/checkout")}
        with:
          persist-credentials: false
      - uses: {_pin("actions/setup-python")}
        with:
          python-version: "3.12"
      - run: pip install -e ".[test]"
      - run: pytest -q
      - run: kodoku heartbeat "{run_path}" --no-scan
  osv:
    permissions:
      actions: read
      contents: read
      security-events: write
    uses: google/osv-scanner-action/.github/workflows/osv-scanner-reusable.yml@{osv_sha} # {osv_tag}
"""


RENOVATE = {
    "$schema": "https://docs.renovatebot.com/renovate-schema.json",
    "extends": ["config:recommended", "helpers:pinGitHubActionDigests"],
    "minimumReleaseAge": "7 days",
    "packageRules": [{"matchManagers": ["pep621"], "rangeStrategy": "pin"}],
    "vulnerabilityAlerts": {"enabled": True, "minimumReleaseAge": None},
}


def write_ci(repo_root: str | Path, run_path: str) -> list[Path]:
    root = Path(repo_root)
    ignored = subprocess.run(["git", "-C", str(root), "check-ignore", "-q", run_path], capture_output=True, timeout=30)
    if ignored.returncode == 0:
        raise ValueError(f"{run_path} is ignored by git, so CI would never see the raised app; copy the run to a "
                         "folder that is committed and point heartbeat there")
    wf = root / ".github" / "workflows" / "heartbeat.yml"
    wf.parent.mkdir(parents=True, exist_ok=True)
    wf.write_text(ci_workflow(run_path), encoding="utf-8")
    ren = root / "renovate.json"
    ren.write_text(json.dumps(RENOVATE, indent=2) + "\n", encoding="utf-8")
    return [wf, ren]
