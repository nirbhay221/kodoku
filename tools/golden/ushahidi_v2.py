"""Boot Ushahidi v2 at its pinned commit, offline, twice, and record its golden answers.

    python tools/golden/ushahidi_v2.py <work dir> [out.json]

The app is built from the authors' own Dockerfile and entrypoint at the commit the jar pins, with one
fix (CRLF line endings in that entrypoint). Its database is MySQL 5.5 loaded from the repo's own
sql/ushahidi.sql, as the authors' docker-compose.yml does. Both run on an internal Docker network with
no route out and no port on the host; the recorder joins that network. Each recording uses a fresh
database and app, so anything that differs between the two is noise.
"""

from __future__ import annotations

import io
import json
import secrets
import subprocess
import sys
import tarfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from kodoku import golden as G  # noqa: E402
from kodoku.gitrepo import Git  # noqa: E402
from kodoku.jar import load_jar  # noqa: E402

HERE = ROOT / "golden" / "ushahidi-v2"
NET = "kodoku-golden-ush"
DB, APP = "kg-ush-db", "kg-ush-app"
DB_IMAGE = "mysql:5.5"  # what the authors' docker-compose.yml uses


def sh(*cmd: str, timeout: int = 900, check: bool = True) -> str:
    p = subprocess.run(list(cmd), capture_output=True, text=True, timeout=timeout)
    if check and p.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd[:4])} failed: {p.stderr[-800:]}")
    return p.stdout


def pinned() -> tuple[Path, str]:
    git = Git(ROOT / ".kodoku-cache")
    organ = next(o for o in load_jar(ROOT / "jar" / "crisis.yaml").organs if o.id == "ushahidi-v2")
    run = sorted((ROOT / "runs").glob("*/run.json"))[-1]
    commit = next(o["commit"] for o in json.loads(run.read_text())["organs"] if o["id"] == organ.id)
    return git, organ, commit


def build(work: Path) -> str:
    git, organ, commit = pinned()
    repo, sha = git.fetch(organ.repo, commit)
    app = work / "app"
    if not app.exists():
        tar = git.run(["archive", "--format=tar", sha], cwd=repo, timeout=300)
        with tarfile.open(fileobj=io.BytesIO(tar)) as t:
            t.extractall(app, filter="data")  # no absolute paths, no .., no links out
    sh("docker", "build", "-q", "-t", "kodoku-golden/ushahidi-v2:base", str(app), timeout=1800)
    sh("docker", "build", "-q", "-t", "kodoku-golden/ushahidi-v2:run", "-f", str(HERE / "Dockerfile.run"),
       str(HERE), timeout=600)
    return sha


def down() -> None:
    sh("docker", "rm", "-f", DB, APP, check=False)
    sh("docker", "network", "rm", NET, check=False)


def up(work: Path) -> None:
    down()
    sh("docker", "network", "create", "--internal", NET)
    dump = (work / "app" / "sql" / "ushahidi.sql").resolve()
    sh("docker", "run", "-d", "--name", DB, "--network", NET, "--label", "kodoku=golden",
       "-e", "MYSQL_ROOT_PASSWORD=root", "-e", "MYSQL_DATABASE=ushahidi", "-e", "MYSQL_USER=ushahidi",
       "-e", "MYSQL_PASSWORD=ushahidi", "-v", f"{dump}:/docker-entrypoint-initdb.d/01-ushahidi.sql:ro", DB_IMAGE)
    sh("docker", "run", "-d", "--name", APP, "--network", NET, "--network-alias", "ushahidi",
       "--label", "kodoku=golden", "-e", "DB_DATABASE=ushahidi", "-e", f"DB_HOST={DB}", "-e", "DB_PORT=3306",
       "-e", "DB_USERNAME=ushahidi", "-e", "DB_PASSWORD=ushahidi",
       "-e", f"SITE_DEFAULT_KEY={secrets.token_hex(16)}", "kodoku-golden/ushahidi-v2:run")
    probe = [{"name": "ready", "request": {"path": "/index.php/api", "query": {"task": "version"}}}]
    for _ in range(60):
        try:
            if G.record(NET, "http://ushahidi", probe, timeout=10)[0].get("status") == 200:
                # the dump may still be loading after the API answers; wait for the database to settle
                time.sleep(5)
                return
        except RuntimeError:
            pass
        time.sleep(5)
    raise RuntimeError("Ushahidi did not come up; see docker logs " + APP)


def verify(work: Path, gold_path: Path) -> dict:
    """A third fresh copy held to the golden file. Anything that fails here is noise the two recordings missed."""
    gold = json.loads(gold_path.read_text(encoding="utf-8"))
    cases = [{"name": c["name"], "request": c["request"]} for c in gold["cases"]]
    try:
        up(work)
        third = G.record(NET, "http://ushahidi", cases)
    finally:
        down()
    return G.check(gold, {c["name"]: G.parse(a) for c, a in zip(cases, third)})


def main() -> None:
    if sys.argv[1] == "--verify":
        rep = verify(Path(sys.argv[2]).resolve(), HERE / "golden.json")
        print(f"matched {len(rep['matched'])}, differs {len(rep['differs'])}, not answered {len(rep['not_answered'])}")
        for d in rep["differs"]:
            print("  ", d["name"], [(x["path"], x["kind"]) for x in d["diffs"]][:5])
        return
    work = Path(sys.argv[1]).resolve()
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else HERE / "golden.json"
    cases = json.loads((HERE / "cases.json").read_text(encoding="utf-8"))
    sha = build(work)
    runs = []
    try:
        for _ in range(2):  # two fresh copies: what differs between them is noise
            up(work)
            runs.append(G.record(NET, "http://ushahidi", cases))
    finally:
        down()
    gold = G.make_golden(cases, runs[0], runs[1])
    gold["app"] = {"organ": "ushahidi-v2", "commit": sha, "database": DB_IMAGE,
                   "built_from": "the repo's own Dockerfile and docker/entrypoint.sh, CRLF fixed"}
    out.write_text(json.dumps(gold, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    for c in gold["cases"]:
        n = c["noise"]
        print(f"{c['name']}: {c['answer']['status']} {c['answer']['type']}"
              f"{' | noise ' + str(n['fields'][:4]) if n['fields'] else ''}"
              f"{' | unordered ' + str(n['unordered']) if n['unordered'] else ''}")


if __name__ == "__main__":
    main()
