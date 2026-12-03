"""Raise a new app from links to dead projects, from the web: the same stages as the command line, one after another,
with the same two stops where a person decides (the fusion plan and the bridges).

A build costs money, so the hub (hub.py) only starts one with the access code, one at a time, under a cap for the
whole build. Each stage is the `kodoku` command itself in its own process; this file only orders them, keeps
their state on disk and passes a person's approval on. A stage that fails stops the build and says which and why.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path

import yaml

from .jar import normalize_repo, repo_problem

MAX_LINKS, MIN_LINKS = 8, 2
STAGES = [  # (name, what it does in words); "approve-*" stages wait for a person
    ("drain", "reading each dead project and pulling out its rules, checked against its code"),
    ("judge", "planning what to fuse, keep and drop, argued by a critic"),
    ("approve-plan", "waiting for a person to approve the fusion plan"),
    ("raise", "writing contracts, blind tests and new code for each part; Burn gates each one"),
    ("links", "handing real records between the parts the plan links"),
    ("relink", "planning bridges between the parts that passed"),
    ("approve-bridges", "waiting for a person to approve the bridges"),
    ("export", "putting the app in the gallery"),
]
ID = re.compile(r"^b-[0-9]{8}t[0-9]{6}-[a-f0-9]{6}$")


class BuildError(ValueError):
    pass


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def organ_id(url: str, taken: set[str]) -> str:
    base = re.sub(r"[^a-z0-9-]+", "-", url.rstrip("/").removesuffix(".git").rsplit("/", 1)[-1].lower()).strip("-")
    base = (base or "project")[:40]
    if not base[0].isalnum():
        base = "p" + base
    name, n = base, 2
    while name in taken:
        name, n = f"{base}-{n}", n + 1
    taken.add(name)
    return name


def make_jar(field: str, links: list[str]) -> dict:
    """The jar a visitor's form describes, or BuildError with every problem."""
    problems = []
    field = (field or "").strip().lower().replace(" ", "-")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,40}", field):
        problems.append("name the field in a few plain words, for example disaster-relief or school-records")
    links = [x.strip() for x in links if x.strip()]
    if not MIN_LINKS <= len(links) <= MAX_LINKS:
        problems.append(f"give {MIN_LINKS} to {MAX_LINKS} links to dead projects, one per line")
    seen: set[str] = set()
    for x in links[:MAX_LINKS + 1]:
        why = repo_problem(x)
        if why:
            problems.append(f"{x[:100]}: {why}")
        elif normalize_repo(x) in seen:
            problems.append(f"{x[:100]} is listed twice")
        seen.add(normalize_repo(x))
    if problems:
        raise BuildError("; ".join(problems))
    taken: set[str] = set()
    return {"field": field, "organs": [{"id": organ_id(x, taken), "repo": x} for x in links]}


class Builds:
    """Builds on disk under `root`, at most one running. `model_args` are the --provider/--model flags every
    stage gets; `cap` is the build's whole budget: Kiro credits when the provider is kiro, else US dollars."""

    def __init__(self, root: str | Path, apps_root: str | Path, model_args: list[str], cap: float,
                 workdir: str | Path | None = None, runner=None):
        self.root, self.apps_root = Path(root), Path(apps_root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.model_args, self.cap = list(model_args), float(cap)
        self.kiro = "kiro" in self.model_args
        self.workdir = Path(workdir or os.getcwd())
        self.run = runner or self._run_command
        self.lock = threading.Lock()
        for d in self.root.iterdir():  # a build the server was running when it stopped cannot be resumed here
            st = self._read(d.name)
            if st and st["state"] == "running":
                self._fail(st, "the server restarted while this stage ran; start a new build")

    # --- state on disk ---------------------------------------------------------------------------------------

    def _path(self, bid: str) -> Path:
        if not ID.fullmatch(bid or ""):
            raise BuildError("no such build")
        return self.root / bid / "status.json"

    def _read(self, bid: str) -> dict | None:
        try:
            return json.loads(self._path(bid).read_text("utf-8"))
        except (OSError, ValueError, BuildError):
            return None

    def _write(self, st: dict) -> None:
        p = self._path(st["id"])
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, p)

    def _fail(self, st: dict, why: str) -> None:
        st["state"], st["problem"], st["ended"] = "failed", why[:2000], now()
        self._write(st)

    def get(self, bid: str) -> dict:
        st = self._read(bid)
        if st is None:
            raise BuildError("no such build")
        return st

    def all(self) -> list[dict]:
        out = [self._read(d.name) for d in self.root.iterdir() if ID.fullmatch(d.name)]
        return sorted((s for s in out if s), key=lambda s: s["started"], reverse=True)

    def busy(self) -> bool:
        return any(s["state"] in ("running", "waiting") for s in self.all())

    # --- starting, approving -------------------------------------------------------------------------------

    def start(self, field: str, links: list[str]) -> dict:
        jar = make_jar(field, links)
        with self.lock:
            if self.busy():
                raise BuildError("a build is already running or waiting for a person; one at a time")
            bid = f"b-{datetime.now(timezone.utc):%Y%m%dt%H%M%S}-{secrets.token_hex(3)}"
            (self.root / bid).mkdir()
            (self.root / bid / "jar.yaml").write_text(yaml.safe_dump(jar, sort_keys=False), encoding="utf-8")
            st = {"id": bid, "field": jar["field"], "links": [o["repo"] for o in jar["organs"]], "started": now(),
                  "state": "running", "stage": STAGES[0][0], "done": [], "problem": "", "log": [], "spent": 0.0,
                  "cap": self.cap, "unit": "Kiro credits" if self.kiro else "US dollars", "run": "", "app": "",
                  "waiting": None, "ended": None}
            self._write(st)
        threading.Thread(target=self._go, args=(bid,), daemon=True).start()
        return st

    def approve(self, bid: str, by: str) -> dict:
        """A person approves what the build is waiting on (the plan or the bridges); the build goes on."""
        by = " ".join((by or "").split())[:100]
        if len(by) < 2:
            raise BuildError("say who you are")
        with self.lock:
            st = self.get(bid)
            if st["state"] != "waiting":
                raise BuildError("this build is not waiting for anyone")
            stage = st["stage"]
            args = (["answer", st["run"], "--by", by, "--approve"] if stage == "approve-plan"
                    else ["relink", st["run"], "--approve", "--by", by])
            code, lines = self.run(args, {})
            st["log"] = (st["log"] + lines)[-60:]
            if code != 0:
                self._fail(st, f"approving failed: {' '.join(lines[-3:])}")
                return st
            st["done"].append({"stage": stage, "by": by, "at": now()})
            st["state"], st["waiting"] = "running", None
            st["stage"] = STAGES[[s for s, _ in STAGES].index(stage) + 1][0]
            self._write(st)
        threading.Thread(target=self._go, args=(bid,), daemon=True).start()
        return st

    # --- running stages ------------------------------------------------------------------------------------

    def _run_command(self, args: list[str], env: dict) -> tuple[int, list[str]]:
        p = subprocess.run([sys.executable, "-m", "kodoku.cli", *args], cwd=self.workdir, capture_output=True,
                           text=True, encoding="utf-8", errors="replace", env={**os.environ, **env}, timeout=12 * 3600)
        lines = []
        for line in (p.stdout + "\n" + p.stderr).splitlines():
            line = line.rstrip()
            if not line:
                continue
            if line.startswith("{"):  # structured logs: keep the event only
                try:
                    line = "· " + json.loads(line).get("event", "")
                except ValueError:
                    pass
            lines.append(line[:300])
        return p.returncode, lines[-40:]

    def _kiro_used(self) -> float | None:
        if not self.kiro:
            return None
        from .llm import KiroModel, kiro_credits_used
        try:
            return kiro_credits_used(KiroModel().cli)
        except Exception:  # noqa: BLE001 - unreadable: the per-stage cap still holds
            return None

    def _budget_env(self, st: dict) -> dict:
        left = max(0.0, st["cap"] - st["spent"])
        if self.kiro:
            return {"KODOKU_MAX_KIRO_CREDITS": f"{left:.2f}"}
        return {"KODOKU_MAX_USD": f"{st['cap']:.2f}", "KODOKU_SPEND_FILE": str(self.root / st["id"] / "spend.json")}

    def _spent_usd(self, st: dict) -> float:
        try:
            return float(json.loads((self.root / st["id"] / "spend.json").read_text("utf-8")).get("usd", 0))
        except (OSError, ValueError, AttributeError):
            return st["spent"]

    def _go(self, bid: str) -> None:
        st = self.get(bid)
        try:
            while st["state"] == "running":
                stage = st["stage"]
                if stage.startswith("approve-"):
                    st["state"], st["waiting"] = "waiting", stage
                    self._write(st)
                    return
                if st["spent"] >= st["cap"]:
                    return self._fail(st, f"the build's cap of {st['cap']:g} {st['unit']} is used up")
                args = self._args(st, stage)
                before = self._kiro_used()
                code, lines = self.run(args, self._budget_env(st))
                after = self._kiro_used()
                if before is not None and after is not None:
                    st["spent"] = round(st["spent"] + max(0.0, after - before), 2)
                elif not self.kiro:
                    st["spent"] = round(self._spent_usd(st), 2)
                st["log"] = (st["log"] + [f"[{stage}]"] + lines)[-60:]
                if stage == "drain" and code == 0:
                    runs = sorted(p for p in (self.root / bid / "runs").iterdir() if (p / "run.json").is_file())
                    st["run"] = str(runs[-1]) if runs else ""
                if stage == "raise" and code == 1:  # some parts failed Burn: go on with the ones that passed
                    raised = sorted(p.parent.name for p in (Path(st["run"]) / "raise").glob("*/raised.json"))
                    if raised:
                        code = 0
                        st["log"].append(f"parts that passed Burn: {', '.join(raised)}")
                if stage == "relink" and code == 1:  # no bridge passed: nothing to approve
                    st["done"].append({"stage": "relink", "note": "no bridge passed its checks", "at": now()})
                    st["stage"] = "export"
                    self._write(st)
                    continue
                if code != 0 and stage != "links":  # a link that fails is shown in the app, not a failed build
                    return self._fail(st, f"{stage} stopped: " + " ".join(lines[-4:]))
                st["done"].append({"stage": stage, "at": now()})
                nxt = [s for s, _ in STAGES].index(stage) + 1
                if nxt == len(STAGES):
                    st["state"], st["ended"] = "done", now()
                else:
                    st["stage"] = STAGES[nxt][0]
                self._write(st)
        except Exception as e:  # noqa: BLE001 - whatever broke, the build must not look like it is still running
            self._fail(st, f"{st['stage']} broke: {type(e).__name__}: {str(e)[:300]}")

    def _args(self, st: dict, stage: str) -> list[str]:
        d = self.root / st["id"]
        if stage == "drain":
            return ["drain", str(d / "jar.yaml"), "--out", str(d / "runs"), "--cache", str(self.root / "cache"),
                    "--assess", *self.model_args]
        if stage == "judge":
            return ["judge", st["run"], *self.model_args]
        if stage == "raise":
            return ["raise", st["run"], *self.model_args]
        if stage == "links":
            return ["links", st["run"]]
        if stage == "relink":
            return ["relink", st["run"], *self.model_args]
        if stage == "export":
            out = self.apps_root / f"{st['field']}-{st['id'][2:10]}"
            st["app"] = out.name
            return ["export", st["run"], str(out)]
        raise BuildError(f"unknown stage {stage}")
