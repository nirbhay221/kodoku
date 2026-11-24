"""Model backends behind one small interface, so the agents never depend on a provider.

The agents speak the Messages API shape (tool_use / tool_result blocks). A backend turns one
request into a `Turn`. The trust in Kodoku does not come from the model: every claim a model makes
is re-checked by code (citations, quotes, plan checks) before anything downstream sees it.

Backends:
- `AnthropicModel`: Claude through the Anthropic API, or through Amazon Bedrock with
  `AnthropicModel.bedrock(region)`. Server-side refusal fallback is on for the Anthropic API.
- `ScriptedModel`: replays fixed turns. Used by the tests; never calls a network.
"""

from __future__ import annotations

import itertools
import os
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

DEFAULT_MODEL = "claude-opus-5-5"
DEFAULT_EFFORT = "high"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
_ids = itertools.count(1)


@dataclass
class ToolCall:
    id: str
    name: str
    input: Any


@dataclass
class Turn:
    content: list            # opaque blocks, appended back to the conversation unchanged
    text: str
    tool_calls: list[ToolCall]
    stop_reason: str
    usage: dict = field(default_factory=dict)


class Model(Protocol):
    provider: str
    name: str
    settings: dict

    def turn(self, system: str, messages: list, tools: list[dict]) -> Turn: ...


class ModelError(RuntimeError):
    """The backend failed after its own retries."""


def _usage(u: Any) -> dict:
    if u is None:
        return {}
    keys = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
    return {k: int(getattr(u, k, 0) or 0) for k in keys}


class AnthropicModel:
    def __init__(self, client: Any = None, model: str = DEFAULT_MODEL, effort: str = DEFAULT_EFFORT,
                 max_tokens: int = 64000, fallbacks: bool = True, provider: str = "anthropic"):
        if client is None:
            import anthropic
            client = anthropic.Anthropic(max_retries=6)  # long runs meet rate limits; the SDK backs off
        self._client = client
        self.provider = provider
        self.name = model
        self.max_tokens = max_tokens
        self.fallbacks = fallbacks
        self.settings = {"effort": effort, "max_tokens": max_tokens, "fallbacks": fallbacks}

    @classmethod
    def bedrock(cls, region: str, model: str = "anthropic." + DEFAULT_MODEL, effort: str = DEFAULT_EFFORT) -> "AnthropicModel":
        import anthropic
        # Server-side fallbacks are not available on Bedrock; a refusal ends that agent's run.
        return cls(anthropic.AnthropicBedrockMantle(aws_region=region, max_retries=6), model, effort,
                   fallbacks=False, provider="bedrock")

    def turn(self, system: str, messages: list, tools: list[dict]) -> Turn:
        import anthropic
        kwargs = dict(
            model=self.name,
            max_tokens=self.max_tokens,
            system=system,
            messages=messages,
            tools=tools,
            output_config={"effort": self.settings["effort"]},
            cache_control={"type": "ephemeral"},
        )
        try:
            if self.fallbacks:
                stream = self._client.beta.messages.stream(betas=[FALLBACK_BETA], fallbacks="default", **kwargs)
            else:
                stream = self._client.messages.stream(**kwargs)
            with stream as s:
                msg = s.get_final_message()
        except (anthropic.APIStatusError, anthropic.APIConnectionError) as e:
            raise ModelError(f"{type(e).__name__}: {e}") from e
        calls = [ToolCall(b.id, b.name, b.input) for b in msg.content if getattr(b, "type", None) == "tool_use"]
        text = "".join(b.text for b in msg.content if getattr(b, "type", None) == "text")
        return Turn(list(msg.content), text, calls, msg.stop_reason or "", _usage(msg.usage))


class ScriptedModel:
    """Replays turns. Each script entry is either a Turn or a function(system, messages, tools) -> Turn,
    so a test can react to what the agent sent (for example, read back a tool result)."""

    provider = "scripted"

    def __init__(self, script: list[Turn | Callable[[str, list, list], Turn]], name: str = "scripted"):
        self._script = list(script)
        self.name = name
        self.settings: dict = {}
        self.calls: list[dict] = []

    def turn(self, system: str, messages: list, tools: list[dict]) -> Turn:
        self.calls.append({"system": system, "messages": [dict(m) for m in messages], "tools": tools})
        if not self._script:
            raise ModelError("script exhausted")
        step = self._script.pop(0)
        return step(system, messages, tools) if callable(step) else step


def tool_turn(*calls: tuple[str, dict], text: str = "") -> Turn:
    """Build a scripted turn that calls tools."""
    blocks: list[dict] = [{"type": "text", "text": text}] if text else []
    tcs = []
    for name, args in calls:
        tid = f"toolu_{next(_ids):06d}"
        blocks.append({"type": "tool_use", "id": tid, "name": name, "input": args})
        tcs.append(ToolCall(tid, name, args))
    return Turn(blocks, text, tcs, "tool_use")


def text_turn(text: str, stop_reason: str = "end_turn") -> Turn:
    return Turn([{"type": "text", "text": text}], text, [], stop_reason)


def from_env(provider: str | None = None, model: str | None = None, effort: str | None = None) -> Model:
    """Build a backend from arguments or KODOKU_PROVIDER / KODOKU_MODEL / KODOKU_EFFORT / AWS_REGION."""
    provider = (provider or os.environ.get("KODOKU_PROVIDER") or "anthropic").lower()
    effort = effort or os.environ.get("KODOKU_EFFORT") or DEFAULT_EFFORT
    model = model or os.environ.get("KODOKU_MODEL")
    if provider == "anthropic":
        return AnthropicModel(model=model or DEFAULT_MODEL, effort=effort)
    if provider == "bedrock":
        region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")
        if not region:
            raise ValueError("bedrock needs AWS_REGION")
        return AnthropicModel.bedrock(region, model or "anthropic." + DEFAULT_MODEL, effort)
    raise ValueError(f"unknown provider {provider!r}; use anthropic or bedrock")
