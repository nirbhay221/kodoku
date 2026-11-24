"""From declarations in many files to one data model per organ.

- A dump (schema.rb, or a SQL file of several tables that is not named like an upgrade) is the current
  schema. Upgrade scripts next to it are the history that led there, so they are not applied on top.
  Columns the history adds but the dump lacks are listed, as a check on that assumption.
- A dump that lacks several columns its history adds is out of date: replayed tables then win over it and
  its other tables receive the added columns (source "dump+history").
- A table with no dump is the result of replaying its directory's steps in natural file order
  (upgrade9 before upgrade10).
- A step on a table created in another directory is applied only when exactly one directory creates
  that table. Otherwise it is reported.
- Models (ORM classes) are linked to parents and registrations first, then used where no table says more.
"""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import PurePosixPath
from typing import Callable

UPGRADE = re.compile(r"(upgrade|update|migrat|patch|diff|alter|delta|changelog)|^\d{2,}[_-]", re.I)
DUMP_MIN_TABLES = 5
STALE_MIN_COLUMNS = 5
MIGRATION_ROOTS = {"migrations", "migrate", "changelogs", "changelog", "liquibase"}


def natural(path: str) -> tuple:
    return tuple((0, int(p), "") if p.isdigit() else (1, 0, p.lower()) for p in re.split(r"(\d+)", path) if p)


def link(entities: list[dict], classes: list[dict]) -> list[dict]:
    """Entities after inheritance and registration are resolved across files."""
    by_kind: dict[str, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
    for c in classes:
        by_kind[c["source"]][c["name"]].append(c)

    def nearest(candidates: list[dict], child: dict) -> dict | None:
        if len(candidates) <= 1:
            return candidates[0] if candidates else None
        same = [c for c in candidates if c["file"] == child["file"]
                or (c.get("package") and c.get("package") == child.get("package"))]
        if len(same) == 1:
            return same[0]

        def closeness(c: dict) -> int:
            a, b = PurePosixPath(c["file"]).parts[:-1], PurePosixPath(child["file"]).parts[:-1]
            n = 0
            while n < min(len(a), len(b)) and a[n] == b[n]:
                n += 1
            return n

        best = max(closeness(c) for c in candidates)
        near = [c for c in candidates if closeness(c) == best]
        return near[0] if len(near) == 1 else None  # several equally near: do not guess

    def inherited(child: dict, source: str, only_mapped: bool, seen: frozenset = frozenset()) -> list[dict]:
        base = child.get("extends")
        if not base or base in seen:
            return []
        parent = nearest(by_kind[source][base], child)
        if parent is None:
            return []
        up = inherited(parent, source, only_mapped, seen | {base})
        if only_mapped and not parent.get("mapped"):
            return up
        return up + [{**f, "inherited_from": f.get("inherited_from", parent["name"])} for f in parent["fields"]]

    def merge(own: list[dict], extra: list[dict]) -> list[dict]:
        names = {f["name"] for f in own}
        return own + list({f["name"]: f for f in extra if f["name"] not in names}.values())

    out = []
    python = defaultdict(list)
    for e in entities:
        if e["source"] in ("django", "sqlalchemy"):
            python[e["class_name"]].append(e)

    def python_chain(e: dict, seen: frozenset = frozenset()) -> tuple[list[dict], bool]:
        fields, confirmed = [], bool(e.get("confirmed", True))
        for base in e.get("bases", []):
            short = base.split(".")[-1]
            options = [p for p in python[short] if p is not e]
            parent = nearest(options, e)
            if parent is None or short in seen:
                continue
            up, ok = python_chain(parent, seen | {short})
            confirmed = confirmed or ok
            if parent.get("abstract"):
                fields += up + [{**f, "inherited_from": short} for f in parent["fields"]]
        return fields, confirmed

    for e in entities:
        if e["source"] == "jpa":
            e = {**e, "fields": merge(e["fields"], inherited(e, "java-class", True))}
            e["primary_key"] = [f["name"] for f in e["fields"] if f.get("primary_key")]
        elif e["source"] in ("django", "sqlalchemy"):
            extra, confirmed = python_chain(e)
            if e.get("abstract") or not confirmed:
                continue
            e = {**e, "fields": merge(e["fields"], extra)}
        out.append(e)

    for source, marker, label in (("java-class", "cupboard-registration", "cupboard"),
                                  ("csharp-class", "ef-dbset", "entity-framework")):
        for name, marks in sorted(by_kind[marker].items()):
            c = nearest(by_kind[source][name], marks[0])
            if c is not None:
                fields = merge(c["fields"], inherited(c, source, False))
                out.append({"name": name, "source": label, "file": c["file"], "line": c["line"], "quote": c["quote"],
                            "fields": fields,
                            "primary_key": [f["name"] for f in fields if f.get("primary_key")]})
    for models in by_kind["kohana-orm"].values():
        for c in models:
            out.append({**c, "name": c["table"], "class_name": c["name"]})
    return out


def apply(table: dict, step: dict, alter: Callable[[dict, dict], bool]) -> bool:
    op, fields = step["op"], table["fields"]
    if op == "alter":
        return alter(table, step)
    if op == "primary-key":
        table["primary_key"] = list(step["primary_key"])
        return True
    name = (step.get("column_name") or (step.get("column") or {}).get("name") or "").lower()
    i = next((n for n, f in enumerate(fields) if f["name"].lower() == name), None)
    if op == "add":
        if i is None:
            fields.append(dict(step["column"]))
        return True
    if i is None:
        return False
    if op == "drop":
        fields.pop(i)
    elif op == "modify":
        fields[i] = dict(step["column"])
    elif op == "rename":
        fields[i] = {**fields[i], "name": step["new_name"], "file": step["file"], "line": step["line"]}
    elif op == "retype":
        fields[i] = {**fields[i], "type": step["new_type"]}
    elif op == "default":
        f = {k: v for k, v in fields[i].items() if k != "default"}
        if step["default"] is not None:
            f["default"] = step["default"]
        f["required"] = bool(f.get("not_null")) and "default" not in f and not f.get("generated")
        fields[i] = f
    elif op == "not-null":
        f = fields[i]
        fields[i] = {**f, "not_null": step["on"],
                     "required": step["on"] and "default" not in f and not f.get("generated")}
    else:
        return False
    return True


def resolve(entities: list[dict], changes: list[dict], alter: Callable[[dict, dict], bool],
            ) -> tuple[list[dict], list[dict]]:
    """(data model, steps that could not be applied). Test fixtures must be left out by the caller."""
    unread: list[dict] = []
    per_file = defaultdict(set)
    for e in entities:
        if e["source"] == "sql":
            per_file[e["file"]].add(e["name"].lower())
    dump_files = {f for f, names in per_file.items()
                  if len(names) >= DUMP_MIN_TABLES and not UPGRADE.search(PurePosixPath(f).name)}
    dump_files |= {e["file"] for e in entities if e["source"] == "rails-schema"}

    steps = [{**e, "op": "create", "table": e["name"], "source_kind": e["source"]}
             for e in entities if e["source"] in ("sql", "sql-in-code")] + [c for c in changes if c["op"] != "sql"]
    steps = [s for s in steps if s["file"] not in dump_files and s.get("table")]
    steps.sort(key=lambda s: (natural(s["file"]), s.get("as_of", s["line"])))

    states: dict[tuple[str, str], dict] = {}
    added: dict[str, dict[str, dict]] = defaultdict(dict)
    homeless = []

    def folder(step: dict) -> str:
        parts = PurePosixPath(step["file"]).parts[:-1]
        for i, part in enumerate(parts):
            if part.lower() in MIGRATION_ROOTS:
                return "/".join(parts[:i + 1])  # migrations/0.5.x and migrations/0.9.x are one history
        return "/".join(parts)

    for s in steps:
        key = (folder(s), s["table"].lower())
        op = s["op"]
        if op == "add":
            added[key[1]][s["column"]["name"].lower()] = s["column"]
        elif op in ("drop", "rename"):
            added[key[1]].pop(s.get("column_name", "").lower(), None)
        if op == "create-like":
            here = states.get((key[0], s["like"].lower()))
            if here is None:
                unread.append({"file": s["file"], "line": s["line"],
                               "reason": f"table {s['table']} is LIKE {s['like']}, which this history has not created"})
                continue
            states[key] = {"name": s["table"], "source": "replayed", "file": s["file"], "line": s["line"],
                           "quote": s["quote"], "fields": [dict(f) for f in here["fields"]],
                           "primary_key": list(here["primary_key"]), "steps_applied": 0}
            continue
        if op == "create":
            states[key] = {"name": s["table"], "source": "replayed", "file": s["file"], "line": s["line"],
                           "quote": s["quote"], "fields": [dict(f) for f in s["fields"]],
                           "primary_key": list(s.get("primary_key") or []), "steps_applied": 0}
            continue
        table = states.get(key)
        if table is None:
            homeless.append(s)
        elif op == "drop-table":
            del states[key]
        elif op == "rename-table":
            table["name"] = s["new_name"]
            states[(key[0], s["new_name"].lower())] = states.pop(key)
        elif apply(table, s, alter):
            table["steps_applied"] += 1
        else:
            unread.append({"file": s["file"], "line": s["line"],
                           "reason": f"{op} of {s['table']} did not fit the replayed table"})

    by_name = defaultdict(list)
    for (_, name), table in states.items():
        by_name[name].append(table)
    in_dump = {e["name"].lower() for e in entities if e["file"] in dump_files}
    for s in homeless:
        name = s["table"].lower()
        if name in in_dump:
            continue  # history of a table whose current form is in the dump
        home = by_name.get(name, [])
        if s.get("if_exists") and (not home or folder(s) == folder(home[0])):
            continue  # the usual "drop it if it is there" before a CREATE
        if len(home) == 1 and s["op"] not in ("drop-table", "rename-table") and apply(home[0], s, alter):
            home[0]["steps_applied"] += 1
        else:
            why = "no CREATE found" if not home else "created in several places" if len(home) > 1 else "did not fit"
            unread.append({"file": s["file"], "line": s["line"],
                           "reason": f"{s['op']} of {s['table']} not applied: {why}"})

    lacking: dict[str, int] = defaultdict(int)
    for e in entities:
        if e["file"] in dump_files:
            have = {f["name"].lower() for f in e["fields"]}
            lacking[e["file"]] += len(set(added.get(e["name"].lower(), {})) - have)
    stale = {f for f, n in lacking.items() if n >= STALE_MIN_COLUMNS}

    candidates = defaultdict(list)
    for e in entities:
        if e["file"] in dump_files:
            candidates[e["name"].lower()].append((1.5 if e["file"] in stale else 0, e))
        elif e["source"] not in ("sql", "sql-in-code"):
            candidates[e["name"].lower()].append((2 if e["fields"] else 3, e))
    for (_, name), table in states.items():
        candidates[name].append((1, table))

    model = []
    for name, options in sorted(candidates.items()):
        best_rank = min(r for r, _ in options)
        # Several copies at the same rank: the last one in file order wins and the others stay listed.
        # Several replayed histories (an old SQL upgrade path and a newer Liquibase one): the one with the
        # most columns wins, since a table gains columns over its life far more often than it loses them.
        tied = sorted([o for o in options if o[0] == best_rank], key=lambda o: (natural(o[1]["file"]), o[1]["line"]))
        if best_rank == 1:
            tied = sorted(tied, key=lambda o: len(o[1]["fields"]))  # stable: file order breaks equal counts
        best = tied[-1][1]
        item = {"name": best["name"], "source": "dump" if best_rank == 0 else "dump+history" if best_rank == 1.5 else best["source"],
                "file": best["file"], "line": best["line"], "quote": best["quote"],
                "fields": [{**f, "file": f.get("file", best["file"])} for f in best["fields"]],
                "primary_key": list(best.get("primary_key") or []),
                "also_declared": sorted({f"{e['file']}:{e['line']}" for _, e in options if e is not best})}
        if best_rank in (0, 1.5):
            have = {f["name"].lower() for f in best["fields"]}
            missing = sorted(set(added.get(name, {})) - have)
            if missing and best_rank == 1.5:
                item["fields"] += [added[name][c] for c in missing]
            elif missing:
                item["history_adds_but_dump_lacks"] = missing
        relations = [r for _, e in options for r in e.get("relations", [])]
        if relations:
            item["relations"] = relations
        model.append(item)
    return model, unread
