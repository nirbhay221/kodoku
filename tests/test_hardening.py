"""Pre-AI hardening: store under concurrency (A3) and the hash-chained audit log (A2)."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest

from kodoku import audit
from kodoku.fuse import open_app, serve_gateway
from kodoku.heartbeat import beat
from kodoku.organ_runtime import Store
from test_raise import call, raised, run_copy  # noqa: F401  (fixtures)

WRITER = """
import sys
from kodoku.organ_runtime import Store
s = Store(sys.argv[1])
for i in range(int(sys.argv[3])):
    s.put("Person", {"id": f"{sys.argv[2]}-{i}", "n": i})
"""

APPENDER = """
import sys
from kodoku import audit
for i in range(int(sys.argv[3])):
    audit.append(sys.argv[1], {"who": sys.argv[2], "i": i})
"""


def _parallel(script: str, target: str, n: int, workers: int = 3) -> None:
    procs = [subprocess.Popen([sys.executable, "-c", script, target, f"w{w}", str(n)],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for w in range(workers)]
    for p in procs:
        out, err = p.communicate(timeout=120)
        assert p.returncode == 0, err[-2000:]


# --- A3 store -----------------------------------------------------------------------------------

def test_store_file_uses_wal_and_busy_timeout(tmp_path):
    s = Store(tmp_path / "s.sqlite")
    assert s._db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert s._db.execute("PRAGMA busy_timeout").fetchone()[0] == Store.BUSY_MS


def test_store_survives_several_writer_processes(tmp_path):
    db = tmp_path / "s.sqlite"
    Store(db)  # create the table first, as open_app does
    _parallel(WRITER, str(db), 150)
    ids = {r["id"] for r in Store(db).all("Person")}
    assert len(ids) == 450 and {"w0-149", "w1-0", "w2-77"} <= ids


def test_store_rolls_back_a_failed_write(tmp_path):
    s = Store(tmp_path / "s.sqlite")
    with pytest.raises(Exception):
        s._write("INSERT INTO records VALUES (?, ?)", ("too", "few"))
    s.put("Person", {"id": "a"})  # no transaction left open
    assert s.get("Person", "a") == {"id": "a"}


# --- A2 audit chain -----------------------------------------------------------------------------

def test_chain_appends_and_verifies(tmp_path):
    log = tmp_path / "a.jsonl"
    assert audit.verify_chain(log) == {"ok": True, "lines": 0, "head": audit.GENESIS,
                                       "first_bad_line": None, "reason": ""}
    first = audit.append(log, {"tool": "x"})
    second = audit.append(log, {"tool": "y"})
    assert (first["seq"], first["prev"], second["seq"]) == (1, audit.GENESIS, 2)
    raw = log.read_bytes().split(b"\n")
    assert second["prev"] == audit.line_hash(raw[0])
    v = audit.verify_chain(log)
    assert v["ok"] and v["lines"] == 2 and v["head"] == audit.line_hash(raw[1])
    with pytest.raises(ValueError):
        audit.append(log, {"seq": 9})


@pytest.mark.parametrize("damage, line, reason", [
    (lambda ls: [ls[0].replace(b'"x"', b'"z"'), ls[1], ls[2]], 2, "prev does not match"),   # edited
    (lambda ls: [ls[0], ls[2]], 2, "seq is 3, expected 2"),                                 # removed
    (lambda ls: [ls[1], ls[0], ls[2]], 1, "seq is 2, expected 1"),                          # reordered
    (lambda ls: [ls[0], b"not json", ls[2]], 2, "not JSON"),
    (lambda ls: [ls[0], b"[1]", ls[2]], 2, "not a JSON object"),
])
def test_chain_catches_tampering(tmp_path, damage, line, reason):
    log = tmp_path / "a.jsonl"
    for t in "xyw":
        audit.append(log, {"tool": t})
    lines = log.read_bytes().split(b"\n")[:-1]
    log.write_bytes(b"\n".join(damage(lines)) + b"\n")
    v = audit.verify_chain(log)
    assert not v["ok"] and v["first_bad_line"] == line and reason in v["reason"], v


def test_incomplete_last_line_is_reported_and_blocks_appends(tmp_path):
    log = tmp_path / "a.jsonl"
    audit.append(log, {"tool": "x"})
    with log.open("ab") as f:
        f.write(b'{"seq": 2, "half')
    v = audit.verify_chain(log)
    assert not v["ok"] and v["first_bad_line"] == 2 and "incomplete" in v["reason"]
    with pytest.raises(ValueError, match="incomplete"):
        audit.append(log, {"tool": "y"})


def test_unchained_log_blocks_appends(tmp_path):
    log = tmp_path / "a.jsonl"
    log.write_text(json.dumps({"tool": "old format"}) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="chained"):
        audit.append(log, {"tool": "y"})


def test_chain_holds_with_several_appending_processes(tmp_path):
    log = tmp_path / "a.jsonl"
    _parallel(APPENDER, str(log), 40)
    v = audit.verify_chain(log)
    assert v["ok"] and v["lines"] == 120, v


# --- A2 in the gateway and Heartbeat ------------------------------------------------------------

ADMIT = {"name": "people__admit_patient", "arguments": {"name": "Ana", "ward": "B2"}}
FIND = {"name": "people__find_person", "arguments": {"name": "ana"}}


def test_gateway_refuses_changes_when_the_chain_is_broken(run_copy):
    s = serve_gateway(open_app(run_copy))
    assert not call(s, "call_tool", ADMIT, accept=True).is_error
    log = run_copy / "live" / "audit.jsonl"
    log.write_bytes(log.read_bytes().replace(b'"ok"', b'"declined"'))  # someone rewrites history
    log.write_bytes(log.read_bytes() + log.read_bytes())               # and duplicates it

    gw = open_app(run_copy)
    assert "broken at line 2" in gw.audit_problem
    s = serve_gateway(gw)
    assert "broken at line 2" in call(s, "app_status", {}).structured_content["audit"]
    r = call(s, "call_tool", ADMIT, accept=True)
    assert r.is_error and "changes stay off" in r.content[0].text
    assert len(gw.store.all("Person")) == 1          # nothing new was written
    assert not call(s, "call_tool", FIND).is_error    # reading still works

    rep = beat(run_copy, None, scan=False)
    assert rep["audit"]["first_bad_line"] == 2 and rep["ok"] is False
    assert rep["environment"]["outcome"] == "skipped"


def test_gateway_reports_a_change_it_could_not_audit(run_copy, monkeypatch):
    gw = open_app(run_copy)
    s = serve_gateway(gw)

    def boom(path, record):
        raise TimeoutError("locked")
    monkeypatch.setattr(audit, "append", boom)
    r = call(s, "call_tool", ADMIT, accept=True)
    assert r.is_error and "could not be written" in r.content[0].text and "Further changes are refused" in r.content[0].text
    monkeypatch.undo()
    r = call(s, "call_tool", ADMIT, accept=True)
    assert r.is_error and "changes stay off" in r.content[0].text


def test_heartbeat_passes_with_an_intact_chain(run_copy):
    s = serve_gateway(open_app(run_copy))
    call(s, "call_tool", ADMIT, accept=True)
    rep = beat(run_copy, None, scan=False)
    assert rep["audit"]["ok"] and rep["audit"]["lines"] == 1 and rep["ok"] is True


# --- A1 logs and traces -------------------------------------------------------------------------

import logging  # noqa: E402

from kodoku import obs  # noqa: E402


def _format(event, **fields):
    rec = logging.LogRecord("kodoku", logging.INFO, __file__, 1, event, None, None)
    rec.fields = fields
    return json.loads(obs.JsonFormatter().format(rec))


def test_log_lines_are_json_with_bound_context_and_redaction():
    with obs.bind(command="ask", run="r1"), obs.bind(target="people", stage=None):
        line = _format("tool call", tool="people__find_person", arguments={"name": "Ana"}, question="where is Ana")
    assert line["event"] == "tool call" and line["command"] == "ask" and line["run"] == "r1"
    assert line["target"] == "people" and "stage" not in line
    assert line["arguments"] == "[redacted]" and line["question"] == "[redacted]"
    assert "Ana" not in json.dumps(line)
    assert "command" not in _format("outside")  # context does not leak out of the block


def _spans(run_dir):
    files = sorted((run_dir / "trace").glob("*.jsonl"))
    return [json.loads(l) for f in files for l in f.read_text(encoding="utf-8").splitlines()]


def test_cli_writes_a_trace_with_tool_spans_and_no_record_values(run_copy):
    from kodoku.cli import main
    obs.start_trace("test", run_copy)
    s = serve_gateway(open_app(run_copy))
    call(s, "call_tool", ADMIT, accept=True)
    obs.flush()
    assert main(["heartbeat", str(run_copy), "--no-scan"]) == 0
    spans = _spans(run_copy)
    names = [sp["name"] for sp in spans]
    assert "execute_tool people__admit_patient" in names and "kodoku heartbeat" in names
    tool = next(sp for sp in spans if sp["name"] == "execute_tool people__admit_patient" and
                sp["attributes"]["kodoku.outcome"] == "ok")
    assert tool["attributes"]["gen_ai.tool.name"] == "people__admit_patient"
    assert tool["attributes"]["kodoku.target"] == "people"
    raw = "".join(f.read_text(encoding="utf-8") for f in (run_copy / "trace").glob("*.jsonl"))
    assert "Ana" not in raw and "B2" not in raw  # record values never reach a trace


def test_agent_spans_carry_usage_and_outcome(tmp_path):
    from kodoku.agent import Budget, Tool, run_agent
    from kodoku.llm import ScriptedModel, Turn, tool_turn
    first = tool_turn(("submit_x", {"v": 1}))
    first = Turn(first.content, first.text, first.tool_calls, first.stop_reason, {"input_tokens": 7, "output_tokens": 3})
    model = ScriptedModel([first])
    submit = Tool("submit_x", "Submit.", {"type": "object", "properties": {"v": {"type": "integer"}},
                                          "required": ["v"], "additionalProperties": False}, lambda _: "")
    obs.start_trace("test", tmp_path)
    r = run_agent(model, "system", "user", [], submit, budget=Budget(max_turns=3), name="assessor demo")
    obs.flush()
    assert r.outcome == "submitted"
    spans = {sp["name"]: sp for sp in _spans(tmp_path)}
    agent = spans["invoke_agent assessor demo"]["attributes"]
    assert agent["kodoku.outcome"] == "submitted" and agent["gen_ai.usage.input_tokens"] == 7
    chat = spans["chat scripted"]["attributes"]
    assert chat["gen_ai.usage.output_tokens"] == 3 and chat["gen_ai.operation.name"] == "chat"
    assert "system" not in json.dumps([sp["attributes"] for sp in _spans(tmp_path)])  # no prompt text


def test_spans_before_the_run_folder_exists_are_kept_until_it_does(tmp_path):
    obs.start_trace("drain", None)
    with obs.span("early"):
        pass
    obs.flush()
    path = obs.trace_to(tmp_path, "drain")
    assert path.parent == tmp_path / "trace"
    assert [sp["name"] for sp in _spans(tmp_path)] == ["early"]


# --- A4 organ isolation: hostile implementations, written straight to disk past the static checks ---

from kodoku.isolation import OrganCrashed, OrganError, OrganProcess  # noqa: E402
from kodoku.organ_runtime import Rejected  # noqa: E402

HOSTILE = '''
import os, sys, time

def env(store):
    return {"keys": sorted(os.environ)}

def hang(store):
    while True:
        pass

def die(store):
    os._exit(7)

def garbage(store):
    os.write(1, b"not the protocol" + bytes([10]))
    time.sleep(1)
    return {}

def chatty(store):
    print("hello from organ code")
    return {"ok": True}

def flood(store):
    for i in range(1000):
        store.put("Person", {"id": str(i)})
    return {}

def hog(store):
    block = bytearray(1024 * 1024 * 1024)
    return {"n": len(block)}

def rule(store):
    raise ValueError("ward is full")

def boom(store):
    return {}["missing"]

def not_json(store):
    return {"s": {1, 2}}

def private(store):
    return {"db": str(store._db)}

def bad_store_call(store):
    return {"x": store.put("", {})}

def spawn(store):
    import subprocess
    return {"rc": subprocess.run([sys.executable, "-c", "print(1)"], capture_output=True).returncode}

def roundtrip(store, *, name):
    pid = store.put("Person", {"name": name})
    return {"found": store.find("Person", name=name), "got": store.get("Person", pid), "deleted": store.delete("Person", pid)}
'''


@pytest.fixture
def hostile(tmp_path):
    impl = tmp_path / "impl.py"
    impl.write_text(HOSTILE, encoding="utf-8")
    procs = []

    def make(**kw):
        p = OrganProcess(impl, Store(), **{"call_timeout": 5.0, **kw})
        procs.append(p)
        return p
    yield make
    for p in procs:
        p.close()


def test_worker_gets_no_secrets(hostile, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-not-real")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "not-real")
    keys = hostile().call("env", {})["keys"]
    assert not any("ANTHROPIC" in k or "AWS" in k or k == "PATH" for k in keys), keys
    assert set(keys) <= {"PYTHONHASHSEED", "PYTHONDONTWRITEBYTECODE", "PYTHONIOENCODING", "SYSTEMROOT", "WINDIR"}


def test_worker_store_round_trip_goes_through_the_parent(hostile):
    p = hostile()
    out = p.call("roundtrip", {"name": "Ana"})
    assert out["found"][0]["name"] == "Ana" and out["got"]["name"] == "Ana" and out["deleted"] is True
    assert p.store.all("Person") == []


def test_hang_is_killed_and_the_next_call_gets_a_fresh_worker(hostile):
    p = hostile(call_timeout=1.5)
    with pytest.raises(OrganCrashed, match="timed out"):
        p.call("hang", {})
    assert p.call("chatty", {}) == {"ok": True}  # print() did not break the protocol either


@pytest.mark.parametrize("tool, needle", [("die", "exited"), ("garbage", "broke the protocol")])
def test_crash_and_protocol_garbage(hostile, tool, needle):
    p = hostile()
    with pytest.raises(OrganCrashed, match=needle):
        p.call(tool, {})
    assert p.call("chatty", {}) == {"ok": True}


def test_store_flood_is_cut_off(hostile):
    p = hostile(max_store_ops=50)
    with pytest.raises(OrganCrashed, match="more than 50 store calls"):
        p.call("flood", {})
    assert len(p.store.all("Person")) == 50


@pytest.mark.parametrize("tool, error, needle", [
    ("rule", Rejected, "ward is full"),
    ("boom", OrganError, "boom failed: KeyError"),
    ("not_json", OrganError, "result is not JSON"),
    ("private", OrganError, "AttributeError"),
    ("bad_store_call", OrganError, "entity must be a non-empty string"),
    ("nope", OrganError, "no such tool"),
    ("_private", OrganError, "no such tool"),
])
def test_tool_errors_keep_the_worker_up(hostile, tool, error, needle):
    p = hostile()
    assert p.call("chatty", {}) == {"ok": True}
    pid = p._proc.pid
    with pytest.raises(error, match=needle) as e:
        p.call(tool, {})
    assert not isinstance(e.value, OrganCrashed)
    assert p.call("chatty", {}) == {"ok": True} and p._proc.pid == pid  # the same worker kept going


@pytest.mark.skipif(sys.platform != "win32", reason="Windows job object limits")
def test_windows_job_object_caps_memory_and_processes(hostile):
    p = hostile(memory_mb=128)
    assert p.call("chatty", {}) == {"ok": True} and p.isolated
    with pytest.raises(OrganError, match="MemoryError"):
        p.call("hog", {})
    with pytest.raises(OrganError):  # a second process is refused by the job
        p.call("spawn", {})


def test_impl_that_does_not_load_is_reported(tmp_path):
    impl = tmp_path / "impl.py"
    impl.write_text("def f(:\n", encoding="utf-8")
    p = OrganProcess(impl, Store())
    with pytest.raises(OrganCrashed, match="did not start: impl did not load: SyntaxError"):
        p.call("f", {})
    p.close()


def test_gateway_survives_a_hanging_organ(run_copy):
    impl = run_copy / "raise" / "people" / "impl.py"
    gw = open_app(run_copy)
    gw.organs["people"].impl.call_timeout = 1.5
    impl_src = impl.read_text(encoding="utf-8")
    try:
        # swap in a hanging find_person behind the gateway's back (the lock check already passed)
        impl.write_text(impl_src.replace("def find_person(store, *, name):",
                                         "def find_person(store, *, name):\n    while True:\n        pass\n\n"
                                         "def _old(store, *, name):"), encoding="utf-8")
        s = serve_gateway(gw)
        r = call(s, "call_tool", FIND)
        assert r.is_error and "timed out" in r.content[0].text
        impl.write_text(impl_src, encoding="utf-8")
        assert not call(s, "call_tool", FIND).is_error  # fresh worker, gateway still serving
    finally:
        impl.write_text(impl_src, encoding="utf-8")
        gw.close()
