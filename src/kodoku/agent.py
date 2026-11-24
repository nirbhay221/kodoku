"""One bounded tool-use loop, shared by every Kodoku agent.

The loop ends only when the agent calls its submit tool with input that passes the submit check,
or when a budget runs out. Every tool input is validated against the tool's schema before the
handler runs; a bad input or a failing handler goes back to the model as an error result, never
as an exception that sinks the run. All tool results of one turn go back in one message.
"""

from __future__ import annotations

import json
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
        res = _agent_loop(model, str(model_name), system, user, tools, submit, check_submit, budget, clock)
        obs.set_attrs(sp, **{"kodoku.outcome": res.outcome, "kodoku.turns": res.turns,
                             "kodoku.tool_calls": res.tool_calls,
                             **{f"gen_ai.usage.{k}": v for k, v in res.usage.items()}})
    obs.log("agent finished", agent=name, outcome=res.outcome, turns=res.turns, tool_calls=res.tool_calls,
            detail=res.detail[:300] if res.outcome != "submitted" else None, **res.usage)
    return res


def _agent_loop(model, model_name, system, user, tools, submit, check_submit, budget, clock) -> AgentResult:
    by_name = {t.name: t for t in tools}
    if submit.name in by_name:
        raise ValueError("submit tool name clashes with a regular tool")
    specs = [t.spec() for t in tools] + [submit.spec()]
    messages: list = [{"role": "user", "content": user}]
    start = clock()
    res = AgentResult(None, "budget")
    usage = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
    warned_at: int | None = None
    nudges = 0

    while True:
        over = (res.turns >= budget.max_turns or clock() - start > budget.max_seconds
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
        if not turn.tool_calls:
            nudges += 1
            if nudges > budget.max_nudges:
                res.outcome, res.detail = "no-tool-use", "the model stopped calling tools"
                break
            messages.append({"role": "user", "content":
                             f"Use the tools to check the code, then finish by calling {submit.name}."})
            continue

        results = []
        for call in turn.tool_calls:
            res.tool_calls += 1
            text, is_error = _run_call(call, by_name, submit, check_submit, turn.stop_reason)
            if call.name == submit.name and not is_error:
                res.submitted, res.outcome = call.input, "submitted"
            results.append({"type": "tool_result", "tool_use_id": call.id, "content": _clip(text),
                            **({"is_error": True} if is_error else {})})
        if res.submitted is not None:
            break
        messages.append({"role": "user", "content": results})

    res.usage = usage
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
            return "not accepted, fix these and call again:\n- " + "\n- ".join(problems[:40]), True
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


class ToolFailure(Exception):
    """Raised by a handler for an expected, explainable failure (file not found, bad range)."""
