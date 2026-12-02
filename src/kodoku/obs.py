"""Logs and traces.

Logs: one JSON object per line on stderr, never stdout (the stdio MCP servers use stdout for the
protocol). Each line carries the context bound with `bind(...)`: command, run, stage, target.

Traces: OpenTelemetry spans, written as JSON lines to `runs/<run>/trace/<time>-<command>.jsonl`.
No collector is needed; the files open in any OTel tool. Span names follow the GenAI and MCP
conventions (still marked Development upstream): `invoke_agent <name>`, `chat <model>`,
`execute_tool <tool>`. The MCP SDK adds its own `tools/call ...` server spans to the same trace.

Never logged or traced: tool argument values, record contents, questions, answers, model text.
Field names that usually carry those are replaced with "[redacted]", so a careless call site still
cannot leak them.
"""

from __future__ import annotations

import unicodedata as _ud


def plain(text: str) -> str:
    """Text safe to show a person who is about to decide: control, invisible and direction-changing characters
    are written out as escapes, so text from a record or a model cannot hide, reorder or overwrite anything."""
    return "".join(c if c == "\n" or _ud.category(c) not in ("Cc", "Cf", "Cs", "Zl", "Zp") else
                   f"\\u{ord(c):04x}" for c in text)

import contextvars
import json
import logging
import sys
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Sequence

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExporter, SpanExportResult

REDACT = {"arguments", "args", "argument_values", "content", "record", "records", "body", "text", "answer",
          "question", "messages", "prompt", "system", "input", "output", "query"}
_ctx: contextvars.ContextVar[dict] = contextvars.ContextVar("kodoku_log_context", default={})
_log = logging.getLogger("kodoku")


def _clean(fields: dict) -> dict:
    out = {}
    for k, v in fields.items():
        if v is None:
            continue
        out[k] = "[redacted]" if k in REDACT else v
    return out


@contextmanager
def bind(**fields: Any) -> Iterator[None]:
    """Add fields to every log line written inside this block (thread and task safe)."""
    token = _ctx.set({**_ctx.get(), **_clean(fields)})
    try:
        yield
    finally:
        _ctx.reset(token)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        line = {"at": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
                "level": record.levelname.lower(), "logger": record.name, "event": record.getMessage(),
                **_ctx.get(), **_clean(getattr(record, "fields", {}) or {})}
        if record.exc_info and record.exc_info[1] is not None:
            e = record.exc_info[1]
            line["error"] = f"{type(e).__name__}: {str(e)[:300]}"
        return json.dumps(line, ensure_ascii=False, default=str)


def setup_logging(level: str = "INFO") -> None:
    """Idempotent. Library loggers stay at WARNING so they do not drown the run."""
    root = logging.getLogger()
    if not any(getattr(h, "_kodoku", False) for h in root.handlers):
        h = logging.StreamHandler(sys.stderr)
        h.setFormatter(JsonFormatter())
        h._kodoku = True  # type: ignore[attr-defined]
        root.addHandler(h)
    root.setLevel(logging.WARNING)
    _log.setLevel(level.upper())


def log(event: str, level: int = logging.INFO, **fields: Any) -> None:
    _log.log(level, event, extra={"fields": fields})


# --- traces --------------------------------------------------------------------------------------

class _FileExporter(SpanExporter):
    """Writes spans as JSON lines. Before a target file is known (Drain creates its run folder as it
    goes), spans are held in memory and written once `trace_to` names the folder."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._path: Path | None = None
        self._held: list[str] = []

    def target(self, path: Path | None) -> None:
        with self._lock:
            self._path = path
            if path is not None:
                path.parent.mkdir(parents=True, exist_ok=True)
                if self._held:
                    with path.open("a", encoding="utf-8") as f:
                        f.writelines(self._held)
                    self._held = []

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        lines = [s.to_json(indent=None) + "\n" for s in spans]
        with self._lock:
            if self._path is None:
                self._held.extend(lines)
                del self._held[:-10000]  # never grow without bound
            else:
                with self._path.open("a", encoding="utf-8") as f:
                    f.writelines(lines)
        return SpanExportResult.SUCCESS

    def shutdown(self) -> None:
        pass


_exporter = _FileExporter()
_provider: TracerProvider | None = None
_setup_lock = threading.Lock()


def _ensure_provider() -> None:
    global _provider
    with _setup_lock:
        if _provider is None:
            from importlib.metadata import version
            _provider = TracerProvider(resource=Resource.create({"service.name": "kodoku",
                                                                 "service.version": version("kodoku")}))
            _provider.add_span_processor(SimpleSpanProcessor(_exporter))
            trace.set_tracer_provider(_provider)


def start_trace(command: str, run_dir: str | Path | None) -> None:
    """Call once per command. With no run folder yet, spans wait in memory for `trace_to`."""
    _ensure_provider()
    _exporter._held = []
    trace_to(run_dir, command)


def trace_to(run_dir: str | Path | None, command: str = "run") -> Path | None:
    if run_dir is None:
        _exporter.target(None)
        return None
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = Path(run_dir) / "trace" / f"{stamp}-{command}.jsonl"
    _exporter.target(path)
    return path


def flush() -> None:
    if _provider is not None:
        _provider.force_flush()


_tracer = trace.get_tracer("kodoku")


@contextmanager
def span(name: str, **attributes: Any) -> Iterator[trace.Span]:
    """A span with redaction applied to its attributes. Non-scalar values are dropped."""
    attrs = {k: v for k, v in _clean(attributes).items() if isinstance(v, (str, bool, int, float))}
    with _tracer.start_as_current_span(name, attributes=attrs) as s:
        yield s


def set_attrs(s: trace.Span, **attributes: Any) -> None:
    s.set_attributes({k: v for k, v in _clean(attributes).items() if isinstance(v, (str, bool, int, float))})
