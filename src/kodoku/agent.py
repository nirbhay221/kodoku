"""One bounded tool-use loop, shared by every Kodoku agent.

The loop ends only when the agent calls its submit tool with input that passes the submit check,
or when a budget runs out. Every tool input is validated against the tool's schema before the
handler runs; a bad input or a failing handler goes back to the model as an error result, never
as an exception that sinks the run. All tool results of one turn go back in one message.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from typing import Any, Callable

import jsonschema

from . import obs
from .llm import Model, ModelError

MAX_RESULT_CHARS = 20000


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    schema: dict
    handler: Callable[[dict], str]

    def spec(self) -> dict:
        return {"name": self.name, "description": self.description, "input_schema": self.schema}


@dataclass(frozen=True)
class Budget:
    max_turns: int = 60
    max_seconds: float = 1200.0
    max_output_tokens: int = 400_000
    grace_turns: int = 2      # turns allowed after the budget warning, to submit what it has
    max_nudges: int = 2       # replies with no tool call before giving up


@dataclass
class AgentResult:
    submitted: dict | None
    outcome: str              # submitted | budget | refusal | model-error | no-tool-use
    detail: str = ""
    turns: int = 0
    tool_calls: int = 0
    usage: dict = field(default_factory=dict)


def _clip(s: str) -> str:
    if len(s) <= MAX_RESULT_CHARS:
        return s
    return s[:MAX_RESULT_CHARS] + f"\n[cut: {len(s) - MAX_RESULT_CHARS} more characters; narrow the request]"


def _schema_error(schema: dict, value: Any) -> str | None:
    errors = sorted(jsonschema.Draft202012Validator(schema).iter_errors(value), key=lambda e: list(e.absolute_path))
    if not errors:
        return None
    e = errors[0]
    where = "/".join(str(p) for p in e.absolute_path) or "(top level)"
    more = f" (and {len(errors) - 1} more problems)" if len(errors) > 1 else ""
    return f"invalid input at {where}: {e.message[:300]}{more}"


def run_agent(model: Model, system: str, user: str, tools: list[Tool], submit: Tool,
              check_submit: Callable[[dict], list[str]] | None = None,
              budget: Budget = Budget(), clock: Callable[[], float] = time.monotonic,
              name: str = "agent") -> AgentResult:
    """`submit.handler` is not called; the validated submit input is returned instead.
    `check_submit` returns problems that make the model fix and resubmit.
    `name` labels the trace span and log lines (for example `assessor personfinder`)."""
    model_name = getattr(model, "model", None) or getattr(model, "name", "model")
    with obs.span(f"invoke_agent {name}", **{"gen_ai.operation.name": "invoke_agent", "gen_ai.agent.name": name,
                                            "gen_ai.request.model": str(model_name)}) as sp:
        loop = _native_loop if getattr(model, "uses_native", False) else _agent_loop
        res = loop(model, str(model_name), system, user, tools, submit, check_submit, budget, clock, name)
        obs.set_attrs(sp, **{"kodoku.outcome": res.outcome, "kodoku.turns": res.turns,
                             "kodoku.tool_calls": res.tool_calls,
                             **{f"gen_ai.usage.{k}": v for k, v in res.usage.items()}})
    obs.log("agent finished", agent=name, outcome=res.outcome, turns=res.turns, tool_calls=res.tool_calls,
            detail=res.detail[:300] if res.outcome != "submitted" else None, **res.usage)
    return res


def _agent_loop(model, model_name, system, user, tools, submit, check_submit, budget, clock,
                agent_name="agent") -> AgentResult:
    by_name = {t.name: t for t in tools}
    if submit.name in by_name:
        raise ValueError("submit tool name clashes with a regular tool")
    specs = [t.spec() for t in tools] + [submit.spec()]
    messages: list = [{"role": "user", "content": user}]
    start = clock()
    res = AgentResult(None, "budget")
    usage = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
    warned_at: int | None = None
    nudges = cutoffs = 0
    waited = getattr(model, "waited", lambda: 0.0)  # time spent waiting out a rate limit is not the agent's
    wait0 = waited()
    last_refusal, work_since = None, 0  # an identical refusal with no other tool call between is an empty resubmit

    while True:
        over = (res.turns >= budget.max_turns or clock() - start - (waited() - wait0) > budget.max_seconds
                or usage["output_tokens"] > budget.max_output_tokens)
        if over and warned_at is None:
            warned_at = res.turns
            messages.append({"role": "user", "content":
                             f"Budget reached. Call {submit.name} now with what you have verified so far. "
                             "Leave out anything you have not checked."})
        if warned_at is not None and res.turns - warned_at >= budget.grace_turns:
            res.outcome, res.detail = "budget", f"stopped after {res.turns} turns without a valid submission"
            break

        with obs.span(f"chat {model_name}", **{"gen_ai.operation.name": "chat",
                                                "gen_ai.request.model": model_name}) as sp:
            try:
                turn = model.turn(system, messages, specs)
            except ModelError as e:
                obs.set_attrs(sp, **{"error.type": "ModelError"})
                res.outcome, res.detail = "model-error", str(e)
                break
            obs.set_attrs(sp, **{"gen_ai.response.finish_reasons": turn.stop_reason,
                                 **{f"gen_ai.usage.{k}": v for k, v in turn.usage.items() if isinstance(v, int)}})
        res.turns += 1
        for k in usage:
            usage[k] += turn.usage.get(k, 0)
        messages.append({"role": "assistant", "content": turn.content})

        if turn.stop_reason == "refusal":
            res.outcome, res.detail = "refusal", "the model declined this request"
            break
        if turn.stop_reason == "pause_turn":
            continue
        if not turn.tool_calls and turn.stop_reason == "max_tokens":
            # cut off mid-reply: say so, rather than a nudge that reads as "you forgot the tools"
            cutoffs += 1
            obs.log("reply cut off at the output limit", agent=agent_name, turn=res.turns)
            if cutoffs > budget.max_nudges:
                res.outcome, res.detail = "no-tool-use", "every reply ran into the output limit"
                break
            messages.append({"role": "user", "content":
                             "Your reply was cut off at the output limit before any tool call. Think less and write "
                             f"less: keep each reply short, and call {submit.name} directly with the answer."})
            continue
        if not turn.tool_calls:
            nudges += 1
            if nudges > budget.max_nudges:
                said = (turn.text or "").strip()  # its own reason, which may be a dispute it never filed
                res.outcome, res.detail = "no-tool-use", "the model stopped calling tools" + (f": {said[-1500:]}"
                                                                                              if said else "")
                break
            messages.append({"role": "user", "content":
                             f"Your reply called no tool. Each reply must call at least one tool; when the "
                             f"work is done, call {submit.name}."})
            continue

        results = []
        for call in turn.tool_calls:
            res.tool_calls += 1
            text, is_error = _run_call(call, by_name, submit, check_submit, turn.stop_reason)
            obs.log("tool called", agent=agent_name, turn=res.turns, tool=call.name, ok=not is_error,
                    **({"problem": text[:300]} if is_error else {}))
            if call.name != submit.name and not is_error:
                work_since += 1
            if call.name == submit.name and is_error:
                obs.log("submission not accepted", agent=agent_name, turn=res.turns, problems=text[:2000])
                empty_resubmit = text == last_refusal and work_since == 0
                last_refusal, work_since = text, 0
                if empty_resubmit:
                    text = ("You submitted again without doing anything since the last refusal, so the same "
                            "problems remain. Submitting again will not change them. Fix each one with the "
                            "other tools first, then submit.\n" + text)
            if call.name == submit.name and not is_error:
                res.submitted, res.outcome = call.input, "submitted"
            results.append({"type": "tool_result", "tool_use_id": call.id, "content": _clip(text),
                            **({"is_error": True} if is_error else {})})
        if res.submitted is not None:
            break
        messages.append({"role": "user", "content": results})

    res.usage = usage
    return res


GRACE_CALLS = 20    # calls a native session may still make once its budget is reached, to record and submit
# Told only to stop reading, a model read on until it was ended and had recorded nothing. So these are then refused.
# Drain reads code; the Judge and its critic read dossiers and the plan. A writer's own draft (view_source) stays
# open, since fixing what a submit refused needs it.
READING = {"list_files", "file_outline", "search_code", "find_symbol", "read_excerpt", "get_item", "view_plan"}


def _native_loop(model, model_name, system, user, tools, submit, check_submit, budget, clock,
                 agent_name="agent") -> AgentResult:
    """The same loop, run by the backend: it calls the tools itself, through MCP, and Kodoku answers. One session
    replaces many turns, so the budget is counted in tool calls (a turn held up to three)."""
    from .kiro_bridge import fit
    from .llm import KIRO_AGAIN, ToolCall
    by_name = {t.name: t for t in tools}
    if submit.name in by_name:
        raise ValueError("submit tool name clashes with a regular tool")
    res = AgentResult(None, "budget", usage={"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0,
                                             "cache_creation_input_tokens": 0})
    start, waited, warned_at, last_refusal, work_since, ended = clock(), 0.0, None, None, 0, ""
    # A session that ends without submitting is not continued unless that was asked for: each one costs credits.
    max_sessions = int(os.environ.get("KODOKU_MAX_KIRO_SESSIONS") or 1)
    max_calls = min(budget.max_turns * 3, int(os.environ.get("KODOKU_MAX_KIRO_CALLS") or 150))

    def on_wait(seconds: float) -> None:
        nonlocal waited
        waited += seconds

    def on_call(name: str, args) -> tuple[str, bool]:
        nonlocal warned_at, last_refusal, work_since, ended
        if res.submitted is not None or ended:
            return "this session has ended", True
        res.tool_calls += 1
        tool = submit if name == submit.name else by_name.get(name)
        args = fit(tool.schema, args or {}) if tool else args
        if warned_at is not None and name in READING:
            text, bad = "not run: no more reading in this session. Record what you have verified, then submit.", True
        else:
            text, bad = _run_call(ToolCall("", name, args), by_name, submit, check_submit, "tool_use")
        obs.log("tool called", agent=agent_name, tool=name, ok=not bad, **({"problem": text[:300]} if bad else {}))
        if name == submit.name:
            if not bad:
                res.submitted, res.outcome = args, "submitted"
                return text, False
            obs.log("submission not accepted", agent=agent_name, problems=text[:2000])
            same = text == last_refusal and work_since == 0
            last_refusal, work_since = text, 0
            if same:
                text = ("You submitted again without doing anything since the last refusal. Fix each problem with the "
                        "other tools first, then submit.\n" + text)
        elif not bad:
            work_since += 1
        text = _clip(text)
        if warned_at is None and (res.tool_calls >= max_calls or clock() - start - waited > budget.max_seconds):
            warned_at = res.tool_calls
        if warned_at is not None:
            if res.tool_calls - warned_at >= GRACE_CALLS:
                ended = f"stopped after {res.tool_calls} tool calls without a valid submission"
            text = (f"Budget reached. Call {submit.name} now with what you have verified so far. Leave out anything "
                    f"you have not checked.\n{text}")
        return text, bad

    def stop() -> str:
        if res.submitted is not None:
            return "submitted"
        if not ended and clock() - start - waited > budget.max_seconds + 300:
            return f"stopped after {res.tool_calls} tool calls: out of time"
        return ended

    specs = [t.spec() for t in tools] + [submit.spec()]
    asked = user
    while True:
        before = res.tool_calls
        with obs.span(f"chat {model_name}", **{"gen_ai.operation.name": "chat", "gen_ai.request.model": model_name}) as sp:
            try:
                said = model.native(system, user, specs, on_call, stop, on_wait)
            except ModelError as e:
                obs.set_attrs(sp, **{"error.type": "ModelError"})
                if res.submitted is None:  # an error after the work was accepted changes nothing
                    res.outcome, res.detail = "model-error", str(e)
                break
        res.turns += 1
        if why := stop():
            if res.submitted is None:
                res.outcome, res.detail = "budget", why
            break
        if res.turns >= max_sessions or res.tool_calls == before:
            res.outcome, res.detail = "no-tool-use", f"the session ended without submitting: {said.strip()[-1500:]}"
            break
        # The next session is told what the last submit was refused for: one that was not believed it was done, and
        # another took a fixable problem for one its tools could not fix.
        user = asked + KIRO_AGAIN + (f"\n\nIts last submit was not accepted:\n{last_refusal[-4000:]}"
                                     if last_refusal else "")
    return res


def _run_call(call, by_name, submit, check_submit, stop_reason) -> tuple[str, bool]:
    if stop_reason == "max_tokens":
        return "your reply was cut off at the output limit, so this call may be incomplete; send it again, smaller", True
    if not isinstance(call.input, dict):
        return "tool input must be a JSON object", True
    if call.name == submit.name:
        err = _schema_error(submit.schema, call.input)
        if err:
            return err, True
        problems = check_submit(call.input) if check_submit else []
        if problems:
            return "not accepted, fix these and call again:\n- " + "\n- ".join(_grouped(problems)[:40]), True
        return "accepted", False
    tool = by_name.get(call.name)
    if tool is None:
        return f"unknown tool {call.name!r}", True
    err = _schema_error(tool.schema, call.input)
    if err:
        return err, True
    try:
        out = tool.handler(call.input)
    except ToolFailure as e:
        return str(e), True
    except Exception as e:  # noqa: BLE001 - a broken handler is reported to the model, not raised
        return f"tool failed: {type(e).__name__}: {e}", True
    return out if isinstance(out, str) else json.dumps(out, ensure_ascii=False), False


def _grouped(problems: list[str]) -> list[str]:
    """The same problem said once, with how many times it occurred, in first-seen order."""
    counts: dict[str, int] = {}
    for p in problems:
        counts[p] = counts.get(p, 0) + 1
    return [p if n == 1 else f"{p} ({n} times)" for p, n in counts.items()]


class ToolFailure(Exception):
    """Raised by a handler for an expected, explainable failure (file not found, bad range)."""
