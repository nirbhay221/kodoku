"""Fuse: every raised organ behind one MCP gateway, over one shared store.

- Only targets whose `raised.json` lock still matches their files are loaded (raising.verify_lock),
  so only code that passed Burn is ever served. Anything else is listed as refused, with the reason.
- Tools are namespaced `<target>__<tool>`, because MCP leaves name collisions to the aggregator.
- The model is not handed every tool at once. The gateway serves three meta-tools: find_tools (keyword
  search over names, descriptions and rule IDs), describe_tool (full schemas) and call_tool. This is the
  on-demand loading pattern; it keeps look-alike tools out of the context until they are needed.
- A tool marked `needs_confirmation` is confirmed by a person through MCP elicitation before it runs.
  A client that cannot ask gets an error, and nothing changes (fail closed).
- Every call is written to an audit log as JSON lines: who, tool, argument keys (not values), outcome.
  Lines are hash-chained (audit.py). If the chain is already broken when the gateway starts, tools that
  change records are refused until a person looks at it: no unaudited change. Read-only tools still work.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import audit as audit_log
from . import obs
from .isolation import OrganError, OrganProcess
from .organ_runtime import CONFIRM_SCHEMA, Organ, Rejected, Store
from .raising import verify_lock

SEP = "__"
MAX_FOUND = 8


class Gateway:
    def __init__(self, raise_dir: str | Path, store: Store, audit_path: str | Path | None = None, who: str = "local"):
        self.raise_dir = Path(raise_dir)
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
        for folder in sorted(p for p in self.raise_dir.iterdir() if p.is_dir()):
            ok, why = verify_lock(folder)
            if ok is None:
                self.refused[folder.name] = why
                continue
            # organ code never loads in this process: each organ runs in its own worker (isolation.py)
            self.organs[folder.name] = Organ(ok["contract"], OrganProcess(folder / "impl.py", store), store)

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
    ("call_tool", "Run one tool by name with arguments that match its input schema. Tools that change records "
     "ask a person to confirm first.",
     {"type": "object", "properties": {"name": {"type": "string", "minLength": 3, "maxLength": 120},
                                       "arguments": {"type": "object"}},
      "required": ["name", "arguments"], "additionalProperties": False}, False),
    ("app_status", "Which organs are served, and which were refused and why.",
     {"type": "object", "properties": {}, "additionalProperties": False}, True),
]


def serve_gateway(gw: Gateway, name: str = "kodoku-app"):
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
            return text({"served": sorted(gw.organs), "refused": gw.refused, "audit": gw.audit_problem or "ok"})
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
        if tool["needs_confirmation"]:
            if params.input_responses is None:
                req = t.ElicitRequest(params=t.ElicitRequestFormParams(
                    message=f"{args['name']} will change records with {json.dumps(inner, ensure_ascii=False)[:400]}. Go ahead?",
                    requested_schema=CONFIRM_SCHEMA))
                return t.InputRequiredResult(input_requests={"ok": req}, request_state=args["name"])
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

    return Server(name, on_list_tools=list_tools, on_call_tool=call_tool)


def open_app(run_dir: str | Path, who: str = "local") -> Gateway:
    run_dir = Path(run_dir)
    live = run_dir / "live"
    live.mkdir(parents=True, exist_ok=True)
    return Gateway(run_dir / "raise", Store(live / "store.sqlite"), live / "audit.jsonl", who)
