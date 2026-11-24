"""For one repo and some table.column pairs: Kodoku's citation, unread notes, and every SQL line naming them.
Usage: diag.py <scratchpad> <set> <repo name> table[.column] ...
"""
import json
import re
import sys
from pathlib import Path

from kodoku import facts as F
from kodoku.gitrepo import BlobReader, Git
from kodoku.index import excluded
from kodoku.jar import load_jar

S, which, name, wanted = Path(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4:]
if which == "jar":
    git = Git(Path(".kodoku-cache"))
    pins = {o["id"]: o["commit"] for o in json.loads(Path("runs/20261120T041551Z/run.json").read_text())["organs"]}
    items = [(o.repo, pins[o.id], o.exclude) for o in load_jar("jar/crisis.yaml").organs]
else:
    git = Git(S / which / "cache", timeout=170)
    items = [(u, None, ()) for u in (S / which / "LIST.txt").read_text().split()]
url, pin, exc = next(i for i in items if i[0].rstrip("/").endswith("/" + name))
repo, sha = git.fetch(url, pin)
fx, text = F.Facts(), {}
with BlobReader(git, repo) as r:
    for e in git.ls_tree(repo, sha):
        if e.is_symlink or e.is_submodule or not e.path_ok or not F.kind_of(e.path) or excluded(e.path, exc) \
                or (e.size or 0) > F.MAX_FACT_FILE:
            continue
        b = r.read(e.oid)
        F.extract(e.path, b, fx)
        text[e.path] = b.decode("utf-8", "replace").split("\n")
F.finish(fx)
d = fx.as_dict()
for w in wanted:
    table, _, column = w.partition(".")
    print(f"########## {w}")
    for t in d["data_model"]:
        if t["name"].lower() == table.lower():
            print(f"  kodoku: {t['source']} {t['file']}:{t['line']} fields={[f['name'] for f in t['fields']]}")
            for f in t["fields"]:
                if column and f["name"].lower() == column.lower():
                    print(f"     field {f['name']} at {f['file']}:{f['line']} not_null={f.get('not_null')}")
    for u in d["skipped"]:
        if table.lower() in u["reason"].lower():
            print(f"  unread: {u['file']}:{u['line']} {u['reason'][:120]}")
    pat = re.compile(rf"\b{re.escape(table)}\b", re.I)
    col = re.compile(rf"\b{re.escape(column)}\b", re.I) if column else None
    for path, lines in sorted(text.items()):
        if not path.lower().endswith((".sql", ".xml")):
            continue
        for i, l in enumerate(lines):
            near = " ".join(lines[max(0, i - 3):i + 1])
            if pat.search(near) and (col is None or col.search(l)):
                print(f"  {path}:{i + 1}: {l.strip()[:150]}")
