"""Referee: real MariaDB 12.3 and Postgres 19 build the tables from the same SQL files Kodoku read.

Per repo:
- each dump Kodoku used is loaded alone into an empty database;
- the replayed tables' files are run in Kodoku's natural order into another empty database.
Then the engine's information_schema is compared with Kodoku's data model for those tables.
The engines run in containers with no network (kodoku-pg, kodoku-maria). SQL goes in on stdin.

Usage: engine_check.py <scratchpad> <set> [<set> ...]
"""
import collections
import json
import re
import subprocess
import sys
from pathlib import Path

from kodoku import facts as F
from kodoku.gitrepo import BlobReader, Git
from kodoku.index import excluded
from kodoku.jar import load_jar
from kodoku.readers.schema import natural

S = Path(sys.argv[1])
PG = re.compile(r"\bSERIAL\b|::\w|\$\$|CREATE\s+EXTENSION|OWNER\s+TO|search_path|\bbytea\b|timestamptz|"
                r"CREATE\s+SEQUENCE|\bCOPY\s+\S+\s+\(.*FROM\s+stdin", re.I)
MY = re.compile(r"`|ENGINE\s*=|AUTO_INCREMENT|UNSIGNED", re.I)
MSSQL = re.compile(r"\[dbo\]|^\s*GO\s*$|NVARCHAR\s*\(\s*MAX\s*\)|IDENTITY\s*\(\s*1\s*,\s*1\s*\)", re.I | re.M)
SYS = "('mysql', 'information_schema', 'performance_schema', 'sys')"


def dialect(sql: str) -> str:
    if len(MSSQL.findall(sql)) >= 3:
        return "mssql"
    pg, my = len(PG.findall(sql)), len(MY.findall(sql))
    return "pg" if pg > my else "my" if my > pg else None  # None: no sign of either


def run(engine: str, db: str, sql: bytes) -> list[str]:
    """Errors the engine reported. The engine keeps going after an error, like an operator would."""
    if engine == "my":
        # a dump may say USE other_db: start from an empty server so every database it makes is its own
        old = subprocess.run(["docker", "exec", "kodoku-maria", "mariadb", "-uroot", "-px", "-N", "-e",
                              f"SELECT schema_name FROM information_schema.schemata WHERE schema_name NOT IN {SYS}"],
                             check=True, capture_output=True).stdout.decode().split()
        drops = "".join(f"DROP DATABASE `{x}`;" for x in old)
        subprocess.run(["docker", "exec", "kodoku-maria", "mariadb", "-uroot", "-px", "-e",
                        f"{drops} CREATE DATABASE `{db}`"], check=True, capture_output=True)
        head = b"SET SESSION sql_mode=''; SET FOREIGN_KEY_CHECKS=0;\n"
        cmd = ["docker", "exec", "-i", "kodoku-maria", "mariadb", "-uroot", "-px", "--force", "--binary-mode",
               "--default-character-set=utf8mb4", db]
    else:
        subprocess.run(["docker", "exec", "kodoku-pg", "psql", "-U", "postgres", "-q", "-c",
                        f'DROP DATABASE IF EXISTS "{db}"', "-c", f'CREATE DATABASE "{db}"'],
                       check=True, capture_output=True)
        # what Flyway or an installer sets up before the scripts: PostGIS, and the app's own schema first
        # on the search path (the schema most often written before a table name)
        named = collections.Counter(m.lower() for m in re.findall(
            rb"(?i)\b(?:TABLE|INTO|ON|REFERENCES|SEQUENCE)\s+(?:IF\s+(?:NOT\s+)?EXISTS\s+)?\"?(\w+)\"?\.\"?\w+", sql))
        schema = next((s.decode() for s, _ in named.most_common() if s not in (b"public", b"pg_catalog")), None)
        head = b"SET client_min_messages = error;\nCREATE EXTENSION IF NOT EXISTS postgis;\n"
        if schema:
            head += f'CREATE SCHEMA IF NOT EXISTS "{schema}";\nSET search_path = "{schema}", public;\n'.encode()
        cmd = ["docker", "exec", "-i", "kodoku-pg", "psql", "-U", "postgres", "-q", "-d", db, "-f", "-"]
    try:
        p = subprocess.run(cmd, input=head + sql, capture_output=True, timeout=300)
    except subprocess.TimeoutExpired:
        return ["TIMEOUT"]
    return [l for l in p.stderr.decode("utf-8", "replace").splitlines() if "ERROR" in l]


def catalog(engine: str, db: str) -> dict[str, dict[str, bool]]:
    """{table: {column: not_null}} as the engine built them."""
    if engine == "my":
        q = ("SELECT c.table_name, c.column_name, c.is_nullable FROM information_schema.columns c "
             "JOIN information_schema.tables t ON t.table_schema = c.table_schema AND t.table_name = c.table_name "
             f"WHERE t.table_type = 'BASE TABLE' AND c.table_schema NOT IN {SYS}")
        out = subprocess.run(["docker", "exec", "kodoku-maria", "mariadb", "-uroot", "-px", "-N", "-B", "-e", q],
                             capture_output=True, check=True).stdout.decode("utf-8", "replace")
    else:
        q = ("SELECT c.table_name, c.column_name, c.is_nullable FROM information_schema.columns c "
             "JOIN information_schema.tables t ON t.table_schema = c.table_schema AND t.table_name = c.table_name "
             "WHERE t.table_type = 'BASE TABLE' AND c.table_schema NOT IN "
             "('pg_catalog', 'information_schema', 'tiger', 'tiger_data', 'topology') "
             "AND c.table_name <> 'spatial_ref_sys'")  # PostGIS's own table
        out = subprocess.run(["docker", "exec", "kodoku-pg", "psql", "-U", "postgres", "-d", db, "-At", "-F", "\t",
                              "-c", q], capture_output=True, check=True).stdout.decode("utf-8", "replace")
    got = collections.defaultdict(dict)
    for row in out.splitlines():
        t, c, n = row.split("\t")
        got[t.lower()][c.lower()] = n == "NO"
    return got


def repos(which):
    if which == "jar":
        git = Git(Path(".kodoku-cache"))
        pins = {o["id"]: o["commit"] for o in json.loads(Path("runs/20261120T041551Z/run.json").read_text())["organs"]}
        return git, [(o.repo, pins[o.id], o.exclude) for o in load_jar("jar/crisis.yaml").organs]
    git = Git(S / which / "cache", timeout=170)
    return git, [(u, None, ()) for u in (S / which / "LIST.txt").read_text().split()]


total = collections.Counter()
for which in sys.argv[2:]:
    git, items = repos(which)
    for url, pin, exc in items:
        name = url.rsplit("/", 1)[-1]
        try:
            repo, sha = git.fetch(url, pin)
        except Exception:
            continue
        fx, sql = F.Facts(), {}
        with BlobReader(git, repo) as r:
            for e in git.ls_tree(repo, sha):
                if e.is_symlink or e.is_submodule or not e.path_ok or not F.kind_of(e.path) \
                        or excluded(e.path, exc) or (e.size or 0) > F.MAX_FACT_FILE:
                    continue
                b = r.read(e.oid)
                F.extract(e.path, b, fx)
                if e.path.lower().endswith(".sql"):
                    sql[e.path] = b
        F.finish(fx)
        everything = {t["name"].lower() for t in fx.as_dict()["data_model"]}
        model = [t for t in fx.as_dict()["data_model"] if t["file"].lower().endswith(".sql")
                 and t["source"] in ("dump", "replayed")]
        if not model:
            continue
        print(f"===== {which}/{name}: {len(model)} tables from SQL files", flush=True)
        # what to give each engine: one database per dump file, one per replayed history
        jobs = collections.defaultdict(list)
        for t in model:
            jobs[("dump", t["file"]) if t["source"] == "dump" else ("replayed", "")].append(t)
        for (kind, file), tables in sorted(jobs.items()):
            if kind == "dump":
                files = [file]
            else:
                # every SQL file that is not a dump, in the order Kodoku replays them
                dumps = {t["file"] for t in model if t["source"] == "dump"}
                # the base dumps first, as an install would, then the upgrade history in Kodoku's order
                files = sorted(dumps, key=natural) + sorted(
                    (p for p in sql if p not in dumps and not re.search(r"(^|/)(tests?|fixtures?)/", p)
                     and not F._ROLLBACK.search(p)), key=natural)  # Kodoku's own rule: rollbacks are not history
            # each file goes to the engine of its own dialect; a history may hold MySQL and Postgres files.
            groups = collections.defaultdict(list)
            for p in files:
                groups[dialect(sql[p].decode("utf-8", "replace"))].append(p)
            # a file with no sign of its dialect follows the dialect of all the files together
            plain = groups.pop(None, [])
            if plain:
                main = dialect(b"\n".join(sql[p] for p in files).decode("utf-8", "replace")) or "my"
                main = "my" if main == "mssql" else main
                keep = set(groups.get(main, []) + plain)
                groups[main] = [p for p in files if p in keep]  # dumps first, then history, as in `files`
            if set(groups) == {"mssql"}:
                print(f"   {kind} {file or str(len(files)) + ' files'}: SQL Server dialect, no engine here; not compared")
                total["tables not compared (SQL Server)"] += len(tables)
                continue
            db = re.sub(r"\W", "_", f"{name}_{kind}")[:60]
            errors, truth = [], {}
            for engine in ("my", "pg"):
                if groups.get(engine):
                    # a file may end without its last semicolon; the next file must not run into it
                    errors += run(engine, db, b"\n;\n".join(sql[p] for p in groups[engine]))
                    truth.update(catalog(engine, db))
            engine = "+".join(e for e in ("my", "pg") if groups.get(e))
            if groups.get("mssql"):
                print(f"      {len(groups['mssql'])} SQL Server files left out")
            c = collections.Counter()
            wrong = []
            for t in tables:
                have = truth.get(t["name"].lower())
                if have is None:
                    c["tables the engine did not build"] += 1
                    wrong.append(f"table {t['name']}: engine has none")
                    continue
                c["tables compared"] += 1
                mine = {f["name"].lower(): bool(f.get("not_null") or f.get("primary_key")) for f in t["fields"]}
                for col in mine.keys() | have.keys():
                    if col not in have:
                        c["columns Kodoku has, engine lacks"] += 1
                        wrong.append(f"{t['name']}.{col}: only Kodoku")
                    elif col not in mine:
                        c["columns engine has, Kodoku lacks"] += 1
                        wrong.append(f"{t['name']}.{col}: only engine")
                    else:
                        c["columns both"] += 1
                        if mine[col] != have[col]:
                            c["not-null disagrees"] += 1
                            wrong.append(f"{t['name']}.{col}: not null Kodoku {mine[col]}, engine {have[col]}")
            built = set(truth) - everything
            c["engine tables Kodoku lacks"] += len(built)
            wrong += [f"table {x}: only engine" for x in sorted(built)]
            total.update(c)
            where = file if kind == "dump" else f"{len(files)} files replayed"
            print(f"   {kind} {where} [{engine.replace('my', 'MariaDB 12.3').replace('pg', 'Postgres 19')}]: {dict(c)}"
                  f" | engine errors {len(errors)}", flush=True)
            for w in wrong[:8]:
                print("      !", w)
            for e in errors[:3]:
                print("      engine:", e[:160])
print("TOTAL", dict(total))
