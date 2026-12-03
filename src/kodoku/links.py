"""Links: the revived targets working together as one body.

The approved plan names each link: one target hands records of a shared entity to another (a message
becomes a report, a hospital admission answers a missing-person record). Raise gives each end a tool of a
fixed shape (raising.link_end_problems): the from side returns {"records": [...]}, the to side takes
{"record": {...}}, both in the shared entity's field names.

A link is checked by code, never by a model:
- both ends must be raised and still match their locks;
- every field the to side requires must always be given by the from side;
- records the from side may emit (generated from its own output schema) are handed to the to side, in a
  scratch store, through the same isolated worker the gateway uses. Any record that does not fit the to
  side's input, or that crashes it, fails the link; at least one record must be taken in.
Only links that pass, and whose two ends have not changed since, are served by the gateway.

Limit: the to side runs on a scratch store that holds only what the check handed it, so code of the to side
that only runs when its own records already exist (a match against an earlier report) is not reached here.
Its own spec tests and Burn cover that part.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from .isolation import OrganError, make_worker
from .organ_runtime import Organ, Rejected, Store
from .raising import verify_lock

MAX_PASS = 200  # records handed on in one pass_link call


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def plan_links(run_dir: str | Path) -> list[dict]:
    """The approved plan's links, then the bridges a person approved for that plan (bridges.py)."""
    from .bridges import approved_bridges
    from .judge import plan_sha256, require_approved
    plan = require_approved(Path(run_dir) / "judge" / "plan.json")
    return plan.get("links", []) + approved_bridges(run_dir, plan_sha256(plan))


def link_needs_confirmation(link: dict) -> bool:
    return link["touches_personal_records"] or link["mode"] == "ai-assisted with human confirmation"


def end_tool(contract: dict, link_id: str, side: str, link: dict | None = None) -> dict | None:
    if link is not None and link.get("bridge"):  # a bridge names the tools it joins
        return next((t for t in contract["tools"] if t["name"] == link[f"{side}_tool"]), None)
    for x in contract.get("links", []):
        if x["link"] == link_id and x["side"] == side:
            return next((t for t in contract["tools"] if t["name"] == x["tool"]), None)
    return None


def _ends(link: dict, raise_dir: Path) -> tuple[dict | None, list[str]]:
    problems, ends = [], {}
    for side in ("from", "to"):
        ok, why = verify_lock(raise_dir / link[side])
        if ok is None:
            problems.append(f"{side} target {link[side]}: {why}")
            continue
        tool = end_tool(ok["contract"], link["id"], side, link)
        if tool is None:
            problems.append(f"{side} target {link[side]} has no tool for {link['id']}")
            continue
        ends[side] = {"lock": ok["lock"], "contract": ok["contract"], "tool": tool,
                      "impl": raise_dir / link[side] / "impl.py"}
    return (ends if not problems else None), problems


def _records(item_schema: dict, samples: int) -> list[dict]:
    from hypothesis import HealthCheck, given, settings
    from .schema_inputs import inputs

    found: dict[str, dict] = {}

    @settings(max_examples=samples, database=None, derandomize=True, deadline=None,
              suppress_health_check=list(HealthCheck))
    @given(inputs(item_schema))
    def draw(x):
        found.setdefault(json.dumps(x, sort_keys=True), x)
    draw()
    return list(found.values())


def lock_marks(ends: dict) -> dict:
    return {side: {k: ends[side]["lock"][k] for k in ("contract_sha256", "impl_sha256")} for side in ends}


def check_link(link: dict, raise_dir: str | Path, samples: int = 40) -> dict:
    raise_dir = Path(raise_dir)
    rep = {"link": link["id"], "from": link["from"], "to": link["to"], "carries": link["carries"], "ok": False,
           "problems": [], "samples": 0, "accepted": 0, "refused": 0, "misfit": 0, "crashed": 0, "locks": {}}
    ends, problems = _ends(link, raise_dir)
    if ends is None:
        rep["problems"] = problems
        return rep
    rep["locks"] = lock_marks(ends)
    bridge = bool(link.get("bridge"))
    if bridge:  # its own shape checks first: a bridge names tools and fields a planned link does not
        from .bridges import bridge_problems
        rep["problems"] += bridge_problems(link, {link["from"]: ends["from"]["contract"],
                                                  link["to"]: ends["to"]["contract"]})
        if rep["problems"]:
            return rep
    key = link.get("from_key", "records") if bridge else "records"
    item = ends["from"]["tool"]["output_schema"]["properties"][key].get("items") or {}
    record = ends["to"]["tool"]["input_schema"]["properties"]["record"]
    if not bridge:
        gap = sorted(set(record.get("required", [])) - set(item.get("required", [])))
        if gap:
            rep["problems"].append(f"the to side requires {', '.join(gap)}, which the from side does not always give")
    from hypothesis.errors import HypothesisException
    try:
        recs = _records(item, samples)
    except (ValueError, HypothesisException) as e:
        rep["problems"].append(f"records of the from side cannot be generated: {type(e).__name__}: {str(e)[:200]}")
        return rep
    if not recs:
        rep["problems"].append("no record of the from side could be generated")
        return rep
    rep["samples"] = len(recs)
    if bridge:  # what the to side is handed is each record made by the bridge's mapping
        from .bridges import apply
        recs = [apply(link["mapping"], r, record) for r in recs]

    def organ(side: str, store: Store) -> Organ:
        return Organ(ends[side]["contract"], make_worker(ends[side]["impl"], store), store)

    store = Store()
    src = organ("from", store)
    try:  # the from side must answer on an empty store, with no input, in its declared shape
        src.call(ends["from"]["tool"]["name"])
    except (Rejected, OrganError, RuntimeError) as e:
        rep["problems"].append(f"the from side failed with no input: {str(e)[:200]}")
    finally:
        src.impl.close()
    dst = organ("to", Store())
    examples: list[str] = []
    try:
        for r in recs:
            try:
                dst.call(ends["to"]["tool"]["name"], record=r)
                rep["accepted"] += 1
            except Rejected as e:
                if str(e).startswith("invalid arguments"):
                    rep["misfit"] += 1
                    if len(examples) < 3:
                        examples.append(f"does not fit the to side: {str(e)[:160]}")
                else:
                    rep["refused"] += 1  # the to side's own rules refused it; that is allowed
            except (OrganError, RuntimeError) as e:
                rep["crashed"] += 1
                if len(examples) < 3:
                    examples.append(f"crashed the to side: {str(e)[:160]}")
    finally:
        dst.impl.close()
    rep["problems"] += examples + _repeat_problems(ends, recs, organ) + _shared_store_problems(link, ends, recs, organ)
    if rep["misfit"]:
        rep["problems"].append(f"{rep['misfit']} of {len(recs)} records the from side may give do not fit the to side")
    if rep["crashed"]:
        rep["problems"].append(f"{rep['crashed']} of {len(recs)} records crashed the to side")
    if not rep["accepted"]:
        rep["problems"].append("the to side took in none of the records")
    rep["ok"] = not rep["problems"]
    return rep


def _repeat_problems(ends: dict, recs: list[dict], organ) -> list[str]:
    """A record handed on twice must not create anything twice (an idempotent consumer)."""
    store = Store()
    dst = organ("to", store)
    tool, doubled = ends["to"]["tool"]["name"], 0
    try:
        for r in recs:
            sizes = []
            for _ in range(2):
                try:
                    dst.call(tool, record=r)
                except (Rejected, OrganError, RuntimeError):
                    pass
                sizes.append(len(store.snapshot()))
            doubled += sizes[1] > sizes[0]
    finally:
        dst.impl.close()
    return [f"taking the same record twice creates it twice ({doubled} of {len(recs)} records); match it to the one "
            "already held"] if doubled else []


def _shared_store_problems(link: dict, ends: dict, recs: list[dict], organ) -> list[str]:
    """Live, both parts use one store. Burn and the check above use a store each, so this is where one part
    meeting the other's records shows: the carried entity is already there when the to side takes a record in,
    and the from side must still answer afterwards."""
    store = Store()
    for r in recs:
        store.put(link["carries"], r)
    src, dst = organ("from", store), organ("to", store)
    took, crashed = 0, ""
    try:
        for r in recs:
            try:
                dst.call(ends["to"]["tool"]["name"], record=r)
                took += 1
            except Rejected:
                pass
            except (OrganError, RuntimeError) as e:
                crashed = crashed or str(e)[:160]
        out = []
        if crashed:
            out.append(f"on one shared store the to side crashes: {crashed}")
        elif not took:
            out.append(f"on one shared store, where the from side's {link['carries']} records already are, the to "
                       "side takes in none of them")
        try:
            src.call(ends["from"]["tool"]["name"])
        except (Rejected, OrganError, RuntimeError) as e:
            out.append(f"on one shared store the from side breaks after the hand-off: {str(e)[:160]}")
        return out
    finally:
        src.impl.close()
        dst.impl.close()


def check_links(run_dir: str | Path, samples: int = 40) -> dict:
    """Check every link of the approved plan and write raise/links.json."""
    run_dir = Path(run_dir)
    links = plan_links(run_dir)
    reports = [check_link(ln, run_dir / "raise", samples) for ln in links]
    out = {"at": _now(), "ok": all(r["ok"] for r in reports), "links": reports}
    (run_dir / "raise").mkdir(parents=True, exist_ok=True)
    target = run_dir / "raise" / "links.json"
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(target)  # a gateway starting now reads the old report or the new one, never half of one
    return out


def servable(run_dir: str | Path) -> tuple[dict[str, dict], dict[str, str]]:
    """Links the gateway may serve: in the approved plan, passed their check, both ends unchanged since.
    Returns (served by id, refused id -> reason)."""
    run_dir = Path(run_dir)
    try:
        links = plan_links(run_dir)
    except Exception as e:  # noqa: BLE001 - no approved plan means no links, said plainly
        return {}, {"*": f"no approved plan: {e}"}
    report_file = run_dir / "raise" / "links.json"
    try:
        checked = {r["link"]: r for r in json.loads(report_file.read_text(encoding="utf-8"))["links"]}
    except (OSError, ValueError, KeyError, TypeError):
        checked = {}
    served, refused = {}, {}
    for ln in links:
        r = checked.get(ln["id"])
        if r is None:
            refused[ln["id"]] = "not checked yet (kodoku links)"
            continue
        if not r["ok"]:
            refused[ln["id"]] = "failed its check: " + "; ".join(r["problems"][:3])
            continue
        ends, problems = _ends(ln, run_dir / "raise")
        if ends is None:
            refused[ln["id"]] = "; ".join(problems)
        elif lock_marks(ends) != r["locks"]:
            refused[ln["id"]] = "an end changed after the link was checked; check it again"
        else:
            served[ln["id"]] = {**ln, "from_tool": ends["from"]["tool"]["name"], "to_tool": ends["to"]["tool"]["name"]}
    return served, refused
