"""Golden master: record what the original app answers, then check the raised organ against it.

The idea follows Twitter's Diffy. The same requests go to two separate, freshly booted copies of the old
app. Any field that differs between those two copies is noise (a clock, a random id, an order the
database does not promise) and is left out of the comparison. Everything else is the old app's
behaviour, quirks included, and the raised organ is held to it.

Answers are compared as JSON paths such as `payload.categories[0].category.title`, so a difference is
reported exactly where it is. Lists are compared by position; a list whose order is itself noise shows
up as noise in the two recordings and is then compared as a multiset instead.
"""

from __future__ import annotations

import json
from typing import Any

MISSING = object()


def flatten(value: Any, prefix: str = "") -> dict[str, Any]:
    """Every leaf of a JSON value under its path. Empty lists and objects are leaves too, so that
    `[]` versus `[1]` is a difference and not silence."""
    out: dict[str, Any] = {}
    if isinstance(value, dict) and value:
        for k in sorted(value):
            out.update(flatten(value[k], f"{prefix}.{k}" if prefix else str(k)))
    elif isinstance(value, list) and value:
        for i, v in enumerate(value):
            out.update(flatten(v, f"{prefix}[{i}]"))
    else:
        out[prefix] = value
    return out


def _list_paths(value: Any, prefix: str = "") -> dict[str, list]:
    """Every list in a JSON value, by path."""
    out: dict[str, list] = {}
    if isinstance(value, dict):
        for k, v in value.items():
            out.update(_list_paths(v, f"{prefix}.{k}" if prefix else str(k)))
    elif isinstance(value, list):
        out[prefix] = value
        for i, v in enumerate(value):
            out.update(_list_paths(v, f"{prefix}[{i}]"))
    return out


def _canon(v: Any) -> str:
    return json.dumps(v, sort_keys=True, ensure_ascii=False)


def noise(first: Any, second: Any) -> dict:
    """What differs between two recordings of the same request.

    `fields`: leaf paths whose value differs or exists in only one recording.
    `unordered`: lists holding the same items in a different order; their order is noise, their
    content is not, and their leaves are then not counted as field noise."""
    unordered = []
    la, lb = _list_paths(first), _list_paths(second)
    for path in sorted(set(la) & set(lb)):
        a, b = la[path], lb[path]
        if a != b and sorted(map(_canon, a)) == sorted(map(_canon, b)):
            unordered.append(path)
    fa, fb = flatten(first), flatten(second)

    def under(path: str) -> bool:
        return any(path == u or path.startswith(u + "[") for u in unordered)

    fields = sorted(p for p in set(fa) | set(fb)
                    if fa.get(p, MISSING) != fb.get(p, MISSING) and not under(p))
    return {"fields": fields, "unordered": unordered}


def _drop(flat: dict[str, Any], ignored: dict) -> dict[str, Any]:
    fields = set(ignored.get("fields", []))
    unordered = ignored.get("unordered", [])
    return {p: v for p, v in flat.items()
            if p not in fields and not any(p == u or p.startswith(u + "[") for u in unordered)}


def compare(expected: Any, actual: Any, ignored: dict | None = None) -> list[dict]:
    """Differences between the old app's answer and the new one, noise left out. Empty means equal."""
    ignored = ignored or {}
    diffs = []
    for path in ignored.get("unordered", []):
        a, b = _list_paths(expected).get(path), _list_paths(actual).get(path)
        if a is None or b is None or sorted(map(_canon, a)) != sorted(map(_canon, b)):
            diffs.append({"path": path, "kind": "list content differs", "expected": a, "actual": b})
    fe, fa = _drop(flatten(expected), ignored), _drop(flatten(actual), ignored)
    for path in sorted(set(fe) | set(fa)):
        e, a = fe.get(path, MISSING), fa.get(path, MISSING)
        if e is MISSING:
            diffs.append({"path": path, "kind": "only in the new answer", "actual": a})
        elif a is MISSING:
            diffs.append({"path": path, "kind": "missing from the new answer", "expected": e})
        elif e != a or type(e) is not type(a):  # "1" and 1 are different answers to a client
            diffs.append({"path": path, "kind": "value differs", "expected": e, "actual": a})
    return diffs


def parse(response: dict) -> Any:
    """An HTTP answer as one JSON value: status, content type and body (parsed when it is JSON)."""
    body = response.get("body", "")
    try:
        body = json.loads(body)
    except (TypeError, ValueError):
        pass
    return {"status": response.get("status"), "type": (response.get("type") or "").split(";")[0].strip(),
            "body": body}


def make_golden(cases: list[dict], first: list[dict], second: list[dict]) -> dict:
    """Golden file from two recordings made on two fresh copies of the old app."""
    if not (len(cases) == len(first) == len(second)):
        raise ValueError("each recording needs one answer per case")
    out = {"cases": []}
    for case, a, b in zip(cases, first, second):
        pa, pb = parse(a), parse(b)
        out["cases"].append({"name": case["name"], "request": case["request"], "answer": pa,
                             "noise": noise(pa, pb)})
    return out


def check(golden: dict, answers: dict[str, Any]) -> dict:
    """Hold new answers (by case name, in the same shape as `parse`) to the golden file."""
    report = {"matched": [], "differs": [], "not_answered": []}
    for case in golden["cases"]:
        if case["name"] not in answers:
            report["not_answered"].append(case["name"])
            continue
        diffs = compare(case["answer"], answers[case["name"]], case["noise"])
        (report["differs"] if diffs else report["matched"]).append(
            {"name": case["name"], "diffs": diffs} if diffs else case["name"])
    return report


# --- recording inside an offline Docker network -------------------------------------------------

# Runs inside a container on the old app's internal network, so the old app never needs a port on
# the host and nothing in the network can reach the internet. Standard library only.
CLIENT = r'''
import json, sys, urllib.error, urllib.parse, urllib.request
job = json.load(sys.stdin)
out = []
for case in job["cases"]:
    r = case["request"]
    url = job["base"] + r["path"]
    if r.get("query"):
        url += "?" + urllib.parse.urlencode(r["query"])
    req = urllib.request.Request(url, method=r.get("method", "GET"))
    try:
        with urllib.request.urlopen(req, timeout=job.get("timeout", 60)) as resp:
            out.append({"status": resp.status, "type": resp.headers.get("Content-Type", ""),
                        "body": resp.read().decode("utf-8", "replace")})
    except urllib.error.HTTPError as e:
        out.append({"status": e.code, "type": e.headers.get("Content-Type", ""),
                    "body": e.read().decode("utf-8", "replace")})
    except Exception as e:
        out.append({"status": None, "type": "", "body": "", "error": type(e).__name__ + ": " + str(e)[:200]})
json.dump(out, sys.stdout)
'''

CLIENT_IMAGE = "python:3.12-slim@sha256:191083cdf6c7bda8c76158983163ead5d5cf7b77cf3033e805bb0f5296f51b4b"


def record(network: str, base: str, cases: list[dict], timeout: int = 60) -> list[dict]:
    """Send every case to the old app from inside its network. One answer per case, in order."""
    import subprocess
    job = json.dumps({"base": base, "cases": cases, "timeout": timeout})
    p = subprocess.run(["docker", "run", "--rm", "-i", "--network", network, "--read-only", "--cap-drop", "ALL",
                        "--security-opt", "no-new-privileges", "--user", "65534:65534", CLIENT_IMAGE,
                        "python", "-I", "-c", CLIENT], input=job, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=timeout * max(len(cases), 1) + 120)
    if p.returncode != 0:
        raise RuntimeError(f"recorder failed: {p.stderr[-500:]}")
    answers = json.loads(p.stdout)
    if len(answers) != len(cases):
        raise RuntimeError("recorder returned the wrong number of answers")
    return answers
