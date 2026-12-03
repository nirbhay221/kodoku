"""Fuse: every raised organ behind one MCP gateway, over one shared store.

- Only targets whose `raised.json` lock still matches their files are loaded (raising.verify_lock),
  so only code that passed Burn is ever served. Anything else is listed as refused, with the reason.
- Tools are namespaced `<target>__<tool>`, because MCP leaves name collisions to the aggregator.
- The model is not handed every tool at once. The gateway serves three meta-tools: find_tools (keyword
  search over names, descriptions and rule IDs), describe_tool (full schemas) and call_tool. This is the
  on-demand loading pattern; it keeps look-alike tools out of the context until they are needed.
- A tool marked `needs_confirmation` is confirmed by a person through MCP elicitation before it runs. Raise
  marks every tool that changes personal records or does an "ai-assisted with human confirmation" capability
  (raising.check_contract), so those are the changes a person decides. Other changes ran through a plan that was
  approved; they are audited and not asked about. A client that cannot ask gets an error, and nothing changes
  (fail closed).
- Every call is written to an audit log as JSON lines: who, tool, argument keys (not values), outcome.
  Lines are hash-chained (audit.py). If the chain is already broken when the gateway starts, tools that
  change records are refused until a person looks at it: no unaudited change. Read-only tools still work.
- Links (links.py) let the revived targets work together: pass_link hands every record one target gives
  to the target the plan links it to. Only links that passed their check, with both ends unchanged since,
  are served. A link that hands on personal records (or whose receiving tool changes them) is confirmed by a
  person once per pass, seeing every record; any other link was decided by the approved plan and runs by itself.
  Every record handed on is audited under the link's name.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import audit as audit_log
from . import obs
from .isolation import OrganError, make_worker
from .links import MAX_PASS, link_needs_confirmation, servable
from .organ_runtime import CONFIRM_SCHEMA, Organ, Rejected, Store
from .raising import verify_lock

SEP = "__"
MAX_FOUND = 8
CONFIRM_CHARS = 8000  # a person confirms only what they were shown in full, so more than this is not asked


def record_keys(records: list[dict]) -> list[str]:
    """One key per record for the hand-off ledger. Two records with equal content are still two records."""
    count: dict[str, int] = {}
    keys = []
    for r in records:
        body = json.dumps(r, sort_keys=True, ensure_ascii=False, default=str)
        count[body] = count.get(body, 0) + 1
        keys.append(hashlib.sha256(f"{count[body]}:{body}".encode("utf-8")).hexdigest())
    return keys


# Field names that hold a person's own data, matched the way data catalogs tag columns by name (OpenMetadata's
# column-name rules; Presidio's structured mapping). A second check, independent of the plan's flags: a change
# through a tool that takes any of them is asked about even if the plan or the contract said it needs no person.
PERSONAL_FIELD = re.compile(
    r"^names?$|(^|_)(first_?names?|last_?names?|full_?names?|given_?names?|family_?names?|surnames?|maiden|nick_?names?"
    r"|alternate_?names?|phones?|mobiles?|msisdn|tel|telephone|e_?mails?|address(es)?|street|birth|dob"
    r"|birth_?date|date_?of_?birth|ages?|sex|gender|passport|national_?id|id_?number|ssn|nin|photos?|faces?|persons?"
    r"|people|patients?|contacts?|next_?of_?kin|relatives?|guardian|reporter|sender|from_?number|author|home"
    r"|race|ethnicity|religion|blood|eye_?colou?r|hair_?colou?r|skin_?colou?r|height|weight|injur\w*|medical|health"
    r"|diagnos\w*|disabilit\w*|last_?seen|clothing|last_?known_?location|username|password|message_?(from|to)|physical|profiles?"
    r"|p_?uuid|written_?by"
    r"|found_?person)($|_)", re.I)


def _names(schema, depth: int = 0) -> set[str]:
    """Every property name in a JSON schema, nested objects and arrays included."""
    if not isinstance(schema, dict) or depth > 6:
        return set()
    out: set[str] = set()
    for k, v in (schema.get("properties") or {}).items():
        out.add(k)
        out |= _names(v, depth + 1)
    for key in ("items", "additionalProperties"):
        out |= _names(schema.get(key), depth + 1)
    for key in ("anyOf", "oneOf", "allOf"):
        for v in schema.get(key) or []:
            out |= _names(v, depth + 1)
    return out


def personal_fields(tool: dict) -> list[str]:
    """Input fields of a tool that hold a person's own data, by name."""
    snake = lambda n: re.sub(r"(?<=[a-z0-9])([A-Z])", r"_\1", n).lower()  # noqa: E731 - camelCase too
    return sorted(n for n in _names(tool.get("input_schema")) if PERSONAL_FIELD.search(snake(n)))


def asks_a_person(tool: dict) -> bool:
    """A change a person decides: marked so by Raise, or taking a person's own data whatever the marks say."""
    return not tool["read_only"] and (bool(tool["needs_confirmation"]) or bool(personal_fields(tool)))


def confirm_state(what: str, payload) -> str:
    """The request_state of a confirmation: what is asked about, plus a hash of exactly what the person saw.
    A yes comes back with this state; if the arguments or records differ by then, the person is asked again."""
    body = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return f"{what}:{hashlib.sha256(body.encode('utf-8')).hexdigest()[:32]}"


PLAN_MISMATCH = "raised for another plan than the one a person approved; raise it again"


def approved_plan_sha(run_dir: str | Path) -> str | None:
    """The hash of this run's approved plan. "" when there is a plan but no valid approval (nothing matches
    it, so nothing is served); None when the folder has no plan at all (the hand-written reference organ)."""
    plan = Path(run_dir) / "judge" / "plan.json"
    if not plan.is_file():
        return None
    from .judge import plan_sha256, require_approved
    try:
        return plan_sha256(require_approved(plan))
    except Exception:  # noqa: BLE001 - unreadable, unapproved or changed: fail closed
        return ""


def plan_matches(ok: dict, approved: str | None) -> bool:
    return approved is None or ok["lock"].get("plan_sha256") == approved


class Gateway:
    @property
    def field(self) -> str:
        """The jar's field (crisis-response, for example), so prompts fit whatever projects were put in."""
        try:
            f = json.loads((self.raise_dir.parent / "run.json").read_text(encoding="utf-8")).get("field")
        except (OSError, ValueError):
            f = None
        return str(f).replace("-", " ") if f else "general"

    def __init__(self, raise_dir: str | Path, store: Store, audit_path: str | Path | None = None, who: str = "local"):
        self.raise_dir = Path(raise_dir)
        self.extractor = None  # model -> AI parts of bridges (bridges.extract); none: their other fields only
        self.extracted: dict[str, dict] = {}  # what was extracted, so a confirmed pass hands on what was shown
        self.store = store
        self.organs: dict[str, Organ] = {}
        self.refused: dict[str, str] = {}
        self.audit_path = Path(audit_path) if audit_path else None
        self.who = who
        self.audit_problem = ""
        if self.audit_path:
            chk = audit_log.verify_chain(self.audit_path)
            if not chk["ok"]:
                self.audit_problem = f"audit log broken at line {chk['first_bad_line']}: {chk['reason']}"
        if not self.raise_dir.is_dir():
            raise FileNotFoundError(f"no raised organs in {self.raise_dir}")
        approved = approved_plan_sha(self.raise_dir.parent)
        for folder in sorted(p for p in self.raise_dir.iterdir() if p.is_dir()):
            ok, why = verify_lock(folder)
            if ok is not None and not plan_matches(ok, approved):
                ok, why = None, PLAN_MISMATCH
            if ok is None:
                self.refused[folder.name] = why
                continue
            # organ code never loads in this process: each organ runs in its own worker (isolation.py)
            self.organs[folder.name] = Organ(ok["contract"], make_worker(folder / "impl.py", store), store)
        self.links: dict[str, dict] = {}
        self.links_refused: dict[str, str] = {}
        if (self.raise_dir.parent / "judge" / "plan.json").is_file():
            served, self.links_refused = servable(self.raise_dir.parent)
            for lid, ln in served.items():
                down = [t for t in (ln["from"], ln["to"]) if t not in self.organs]
                if down:
                    self.links_refused[lid] = f"{', '.join(down)} is not served"
                else:
                    self.links[lid] = ln


    # --- catalogue ---------------------------------------------------------------------------

    def catalogue(self) -> list[dict]:
        return [{**tool, "name": f"{t}{SEP}{tool['name']}", "target": t}
                for t, o in sorted(self.organs.items()) for tool in o.contract["tools"]]

    def find(self, query: str) -> list[dict]:
        words = [w for w in re.findall(r"[a-z0-9]+", query.lower()) if len(w) > 1]
        scored = []
        for t in self.catalogue():
            hay = " ".join([t["name"].replace("_", " "), t["description"], " ".join(t["rules"])]).lower()
            score = sum(hay.count(w) for w in words)
            if score:
                scored.append((-score, t["name"], t))
        return [{"name": t["name"], "description": t["description"], "read_only": t["read_only"],
                 "needs_confirmation": t["needs_confirmation"]} for _, _, t in sorted(scored)[:MAX_FOUND]]

    def resolve(self, name: str) -> tuple[Organ, dict]:
        target, _, tool = name.partition(SEP)
        organ = self.organs.get(target)
        if organ is None or tool not in organ.tools:
            raise Rejected(f"no tool {name!r}; use find_tools to search")
        return organ, organ.tools[tool]

    def close(self) -> None:
        """Stop every organ worker. Also happens when the process exits (job object, closed pipes)."""
        for o in self.organs.values():
            if hasattr(o.impl, "close"):
                o.impl.close()

    def audit(self, tool: str, args: dict, outcome: str) -> bool:
        """False when the line could not be written; from then on, changes are refused."""
        if not self.audit_path:
            return True
        try:
            audit_log.append(self.audit_path, {
                "at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "who": self.who, "tool": tool,
                "argument_keys": sorted(args) if isinstance(args, dict) else [], "outcome": outcome})
        except (OSError, ValueError) as e:  # TimeoutError is an OSError
            self.audit_problem = f"audit log could not be written: {e}"
            return False
        return True


META_TOOLS = [
    ("find_tools", "Search the app's tools by what you need to do, in plain words. Returns up to 8 tool names "
     "with descriptions. Call describe_tool before using one.",
     {"type": "object", "properties": {"query": {"type": "string", "minLength": 1, "maxLength": 300}},
      "required": ["query"], "additionalProperties": False}, True),
    ("describe_tool", "Full input and output schema of one tool found with find_tools.",
     {"type": "object", "properties": {"name": {"type": "string", "minLength": 3, "maxLength": 120}},
      "required": ["name"], "additionalProperties": False}, True),
    ("call_tool", "Run one tool by name with arguments that match its input schema. Tools that change personal "
     "records ask a person to confirm first.",
     {"type": "object", "properties": {"name": {"type": "string", "minLength": 3, "maxLength": 120},
                                       "arguments": {"type": "object"}},
      "required": ["name", "arguments"], "additionalProperties": False}, False),
    ("app_status", "Which organs are served, and which were refused and why.",
     {"type": "object", "properties": {}, "additionalProperties": False}, True),
    ("list_links", "How the app's parts work together: each link hands records from one part to another.",
     {"type": "object", "properties": {}, "additionalProperties": False}, True),
    ("pass_link", "Hand every record one part gives to the part a link joins it to, for example new hospital "
     "admissions to the missing-person registry. Links that touch personal records ask a person to confirm.",
     {"type": "object", "properties": {"link": {"type": "string", "minLength": 6, "maxLength": 70}},
      "required": ["link"], "additionalProperties": False}, False),
]


def link_view(ln: dict) -> dict:
    return {**{k: ln[k] for k in ("id", "plain", "from", "to", "carries", "mode", "touches_personal_records")},
            "bridge": bool(ln.get("bridge"))}  # planned after Burn, between parts that passed


def serve_gateway(gw: Gateway, name: str = "kodoku-app", ask_every_change: bool = False):
    """`ask_every_change` is for a session a model drives on a person's behalf (live.ask): every change is asked
    about, not only the ones a person must decide, and links are not passed from it."""
    import mcp_types as t
    from mcp.server.lowlevel import Server

    specs = [t.Tool(name=n, description=d, input_schema=s,
                    annotations=t.ToolAnnotations(read_only_hint=ro, destructive_hint=not ro, open_world_hint=False))
             for n, d, s, ro in META_TOOLS]
    schemas = {n: s for n, _, s, _ in META_TOOLS}

    async def list_tools(ctx, params):
        return t.ListToolsResult(tools=specs)

    def text(obj: Any, error: bool = False):
        body = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False)
        return t.CallToolResult(content=[t.TextContent(type="text", text=body)], is_error=error,
                                structured_content=None if error or not isinstance(obj, dict) else obj)

    async def call_tool(ctx, params):
        import jsonschema
        args = params.arguments or {}
        if params.name not in schemas:
            return text(f"unknown tool {params.name}", True)
        errs = list(jsonschema.Draft202012Validator(schemas[params.name]).iter_errors(args))
        if errs:
            return text(f"invalid arguments: {errs[0].message[:200]}", True)
        if params.name == "find_tools":
            return text({"tools": gw.find(args["query"])})
        if params.name == "app_status":
            return text({"served": sorted(gw.organs), "refused": gw.refused, "audit": gw.audit_problem or "ok",
                         "links": sorted(gw.links), "links_refused": gw.links_refused})
        if params.name == "list_links":
            return text({"links": [link_view(ln) for _, ln in sorted(gw.links.items())],
                         "refused": gw.links_refused})
        if params.name == "pass_link":
            with obs.span(f"pass_link {args['link']}", **{"kodoku.link": args["link"]}):
                return pass_link(args["link"], params)
        try:
            organ, tool = gw.resolve(args["name"])
        except Rejected as e:
            return text(str(e), True)
        if params.name == "describe_tool":
            return text({"name": args["name"], **{k: tool[k] for k in ("description", "read_only", "needs_confirmation",
                                                                        "rules", "input_schema", "output_schema")}})
        with obs.span(f"execute_tool {args['name']}", **{"gen_ai.operation.name": "execute_tool",
                                                         "gen_ai.tool.name": args["name"],
                                                         "kodoku.target": args["name"].partition(SEP)[0]}) as sp:
            result = run_organ_tool(organ, tool, args, params)
            if not isinstance(result, t.CallToolResult):
                outcome = "asking a person"  # elicitation round trip; the call comes back with the answer
            else:
                outcome = "error" if result.is_error else "ok"
            obs.set_attrs(sp, **{"kodoku.outcome": outcome, **({"error.type": "tool_error"} if outcome == "error" else {})})
        obs.log("tool call", tool=args["name"], outcome=outcome, who=gw.who)
        return result

    def run_organ_tool(organ, tool, args, params):
        inner = args["arguments"]
        if gw.audit_problem and not tool["read_only"]:
            return text(f"refused: {gw.audit_problem}; changes stay off until a person checks it", True)
        if not tool["read_only"] and (asks_a_person(tool) or ask_every_change):
            state = confirm_state(args["name"], inner)
            shown = obs.plain(json.dumps(inner, ensure_ascii=False))
            if len(shown) > CONFIRM_CHARS:
                gw.audit(args["name"], inner, "refused")
                return text(f"refused: the change is {len(shown)} characters, too long to show a person in full "
                            f"(at most {CONFIRM_CHARS}); make it smaller", True)
            if params.input_responses is None or params.request_state != state:
                req = t.ElicitRequest(params=t.ElicitRequestFormParams(
                    message=f"{args['name']} will change records with {shown}. Go ahead?",
                    requested_schema=CONFIRM_SCHEMA))
                return t.InputRequiredResult(input_requests={"ok": req}, request_state=state)
            ans = params.input_responses.get("ok")
            if not (isinstance(ans, t.ElicitResult) and ans.action == "accept" and (ans.content or {}).get("ok") is True):
                gw.audit(args["name"], inner, "declined")
                return text("not confirmed; nothing was changed", True)
        try:
            out = organ.call(tool["name"], **inner)
        except Rejected as e:
            gw.audit(args["name"], inner, "refused")
            return text(str(e), True)
        except OrganError as e:  # hang, crash, flood or an exception inside the tool; message holds no values
            gw.audit(args["name"], inner, "error")
            return text(str(e), True)
        except Exception as e:  # noqa: BLE001 - a broken organ reports an error, it does not take the gateway down
            gw.audit(args["name"], inner, "error")
            return text(f"{args['name']} failed: {type(e).__name__}", True)
        if not gw.audit(args["name"], inner, "ok") and not tool["read_only"]:
            return text(f"{args['name']} ran, but {gw.audit_problem}. Further changes are refused.", True)
        return text(out)

    def pass_link(lid: str, params):
        ln = gw.links.get(lid)
        if ln is None:
            why = gw.links_refused.get(lid)
            return text(f"link {lid} is not served" + (f": {why}" if why else "; use list_links"), True)
        name = lid
        if ask_every_change:
            return text("links are passed by the app itself, not from a question; nothing was handed on", True)
        if gw.audit_problem:
            return text(f"refused: {gw.audit_problem}; changes stay off until a person checks it", True)
        src, dst = gw.organs[ln["from"]], gw.organs[ln["to"]]
        try:
            records = src.call(ln["from_tool"])[ln.get("from_key", "records") if ln.get("bridge") else "records"]
            left_out = 0
            if ln.get("bridge"):  # a bridge hands on what its approved mapping makes of each record
                from .bridges import apply, belongs, extract, extract_fields
                kept = [r for r in records if belongs(ln, r)]
                left_out, records = len(records) - len(kept), kept
                takes = dst.tools[ln["to_tool"]]["input_schema"]["properties"]["record"]
                found = (extract(gw.extractor, ln, records[:MAX_PASS], cache=gw.extracted)
                         if gw.extractor and extract_fields(ln) else [])
                found += [{}] * (len(records) - len(found))  # past one pass: their other fields, words next time
                records = [apply(ln["mapping"], r, takes, extra) for r, extra in zip(records, found)]
        except (Rejected, OrganError, RuntimeError) as e:
            gw.audit(name, {}, "error")
            return text(f"{ln['from']} could not give its records: {str(e)[:200]}", True)
        if not records:
            gw.audit(name, {}, "ok")
            return text({"link": lid, "given": 0, "taken": 0, "refused": [], "note": "nothing to hand on",
                         **({"not_for_this_link": left_out} if ln.get("only_when") else {})})
        # Records handed on least often go first, so every record gets its turn however many there are. A record
        # goes again in a later pass: the other side may only now hold what it belongs to (an admission first, the
        # missing-person report later). The link check makes sure taking a record again creates nothing again.
        ledger = gw.store.handed(lid)
        todo = sorted(zip(record_keys(records), records), key=lambda x: ledger.get(x[0], 0))
        # A link that hands on personal records, or whose receiving tool changes them, is a change a person
        # decides: they see every record. Any other link was decided by the approved plan and runs by itself.
        ask = link_needs_confirmation(ln) or asks_a_person(dst.tools[ln["to_tool"]])
        if not ask:
            pairs = todo[:MAX_PASS]
        else:
            pairs, shown = [], ""
            for key, r in todo[:MAX_PASS]:
                line = "\n- " + obs.plain(json.dumps(r, ensure_ascii=False, sort_keys=True))
                if len(line) > CONFIRM_CHARS and not pairs:
                    return text(f"refused: one record is {len(line)} characters, too long to show a person in full",
                                True)
                if len(shown) + len(line) > CONFIRM_CHARS:
                    break  # the rest goes in the next pass, shown in full then
                pairs.append((key, r))
                shown += line
            batch = [r for _, r in pairs]
            state = confirm_state(lid, batch)
            if params.input_responses is None or params.request_state != state:
                req = t.ElicitRequest(params=t.ElicitRequestFormParams(
                    message=(f"{lid} will hand {len(batch)} {ln['carries']} records from {ln['from']} to {ln['to']}"
                             f" ({obs.plain(ln['plain'])}):{shown}\nGo ahead?"),
                    requested_schema=CONFIRM_SCHEMA))
                return t.InputRequiredResult(input_requests={"ok": req}, request_state=state)
            ans = params.input_responses.get("ok")
            if not (isinstance(ans, t.ElicitResult) and ans.action == "accept"
                    and (ans.content or {}).get("ok") is True):
                gw.audit(name, {}, "declined")
                return text("not confirmed; nothing was handed on", True)
        taken, refused = 0, []
        for i, (key, r) in enumerate(pairs):
            try:
                gw.store.mark_handed(lid, key)
                dst.call(ln["to_tool"], record=r)
            except Rejected as e:
                refused.append({"index": i, "reason": str(e)[:200]})
                outcome = "refused"
            except (OrganError, RuntimeError) as e:
                refused.append({"index": i, "reason": f"error: {str(e)[:160]}"})
                outcome = "error"
            else:
                taken += 1
                outcome = "ok"
            if not gw.audit(f"{name} {ln['to']}{SEP}{ln['to_tool']}", {"record": r}, outcome):
                return text(f"{lid} stopped after {i + 1} records: {gw.audit_problem}", True)
        return text({"link": lid, "given": len(records), "taken": taken, "refused": refused,
                     "left_for_next_pass": sum(ledger.get(k, 0) == 0 for k, _ in todo[len(pairs):]),
                     **({"not_for_this_link": left_out} if ln.get("only_when") else {})})

    return Server(name, on_list_tools=list_tools, on_call_tool=call_tool)


def open_app(run_dir: str | Path, who: str = "local") -> Gateway:
    run_dir = Path(run_dir)
    live = run_dir / "live"
    live.mkdir(parents=True, exist_ok=True)
    return Gateway(run_dir / "raise", Store(live / "store.sqlite"), live / "audit.jsonl", who)
