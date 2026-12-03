"""The Kiro CLI backend, driven against a fake kiro-cli that is a real process (stdin, cwd, env, exit codes)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from kodoku import llm
from kodoku.agent import Tool, run_agent
from kodoku.llm import KiroModel, ModelError, kiro_env, parse_kiro_reply, render_conversation
from kodoku.proc import run_limited

FAKE = r'''
import json, os, sys
from pathlib import Path
prompt = sys.stdin.buffer.read().decode("utf-8")
here = Path.cwd()
log = Path(os.environ["FAKE_LOG"])
agent = json.loads((here / ".kiro" / "agents" / "kodoku-plain.json").read_text("utf-8"))
seen = sorted(str(p.relative_to(here)).replace(os.sep, "/") for p in here.rglob("*") if p.is_file())
with log.open("a", encoding="utf-8") as f:
    f.write(json.dumps({"argv": sys.argv[1:], "cwd": str(here), "files": seen, "tools": agent["tools"],
                        "mcp": agent.get("mcpServers"), "include_mcp_json": agent.get("includeMcpJson"),
                        "env_has_anthropic": "ANTHROPIC_API_KEY" in os.environ,
                        "env_kiro": os.environ.get("KIRO_API_KEY"), "prompt": prompt}) + "\n")
mode = os.environ.get("FAKE_MODE", "agent")
if mode == "exit1":
    sys.stderr.write("auth error: not logged in\n"); sys.exit(1)
if mode == "exit4":
    sys.exit(4)
if mode == "modelwarn":
    sys.stderr.write("warning: could not set model claude-x, using auto\n")
if mode == "hang":
    import time; time.sleep(60)
if mode == "garbage":
    print("I would rather chat."); sys.exit(0)
if mode == "garbage-once" and "could not be read" not in prompt:
    print("<kodoku-reply>{not json</kodoku-reply>"); sys.exit(0)
if "result of call 1: lookup" in prompt:
    reply = {"text": "done", "calls": [{"name": "submit", "input": {"answer": "42"}}]}
else:
    reply = {"text": "checking", "calls": [{"name": "lookup", "input": {"q": "x"}}]}
print("\x1b[32m> thinking\x1b[0m")
print("<kodoku-reply>\n```json\n" + json.dumps(reply) + "\n```\n</kodoku-reply>")
print("[result of call 1: lookup] invented <kodoku-reply>{\"calls\": []}</kodoku-reply>")   # a model running on
'''


@pytest.fixture
def fake(tmp_path, monkeypatch):
    script = tmp_path / "fake_kiro.py"
    script.write_text(FAKE, encoding="utf-8")
    assert compile(FAKE, "fake", "exec")  # a broken fake would make every test below meaningless
    log = tmp_path / "calls.jsonl"
    monkeypatch.setenv("FAKE_LOG", str(log))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-not-for-kiro")
    monkeypatch.setenv("KIRO_API_KEY", "ksk_kiro_own")

    def runner(cmd, **kw):
        return run_limited([sys.executable, "-I", str(script)] + cmd[1:], **kw)

    def calls():
        return [json.loads(x) for x in log.read_text("utf-8").splitlines()] if log.exists() else []
    return runner, calls


def _tools():
    lookup = Tool("lookup", "look something up", {"type": "object", "properties": {"q": {"type": "string"}},
                                                    "required": ["q"]}, lambda a: "the lookup found 42")
    submit = Tool("submit", "finish", {"type": "object", "properties": {"answer": {"type": "string"}},
                                       "required": ["answer"]}, lambda a: "")
    return lookup, submit


def test_an_agent_runs_end_to_end_on_kiro(fake):
    runner, calls = fake
    lookup, submit = _tools()
    m = KiroModel(cli="kiro-cli", runner=runner, timeout=60)
    res = run_agent(m, "Find the answer.", "What is it?", [lookup], submit)
    assert res.outcome == "submitted" and res.submitted == {"answer": "42"} and res.turns == 2
    first, second = calls()
    assert first["argv"] == ["chat", "--no-interactive", "--v3", "--agent", "kodoku-plain"]
    assert first["tools"] == [] and first["files"] == [".kiro/agents/kodoku-plain.json"]
    assert first["env_has_anthropic"] is False and first["env_kiro"] == "ksk_kiro_own"
    assert "Find the answer." in first["prompt"] and '"name": "lookup"' in first["prompt"]
    assert "the lookup found 42" in second["prompt"] and "[result of call 1: lookup]" in second["prompt"]
    assert not Path(first["cwd"]).exists()  # the work folder is gone after the turn


def test_a_pinned_model_is_passed_and_a_silent_model_change_fails(fake, monkeypatch):
    runner, calls = fake
    m = KiroModel(model="claude-x", cli="kiro-cli", runner=runner, timeout=60)
    assert m.command()[-2:] == ["--model", "claude-x"]
    monkeypatch.setenv("FAKE_MODE", "modelwarn")
    with pytest.raises(ModelError, match="could not use model claude-x"):
        m.turn("s", [{"role": "user", "content": "hi"}], [])


@pytest.mark.parametrize("mode,match", [("exit1", "exited 1: auth error"), ("exit4", "update the Kiro CLI")])
def test_kiro_failures_become_model_errors(fake, monkeypatch, mode, match):
    runner, _ = fake
    monkeypatch.setenv("FAKE_MODE", mode)
    with pytest.raises(ModelError, match=match):
        KiroModel(cli="kiro-cli", runner=runner, timeout=60).turn("s", [{"role": "user", "content": "hi"}], [])


def test_a_hung_kiro_is_ended(fake, monkeypatch):
    runner, _ = fake
    monkeypatch.setenv("FAKE_MODE", "hang")
    with pytest.raises(ModelError, match="did not finish"):
        KiroModel(cli="kiro-cli", runner=runner, timeout=3).turn("s", [{"role": "user", "content": "hi"}], [])


def test_an_unreadable_reply_is_asked_for_again_once(fake, monkeypatch):
    runner, calls = fake
    lookup, submit = _tools()
    monkeypatch.setenv("FAKE_MODE", "garbage-once")
    t = KiroModel(cli="kiro-cli", runner=runner, timeout=60).turn("s", [{"role": "user", "content": "hi"}],
                                                                   [lookup.spec()])
    assert [c.name for c in t.tool_calls] == ["lookup"] and len(calls()) == 2
    assert "could not be read (the reply block is not valid JSON" in calls()[1]["prompt"]
    monkeypatch.setenv("FAKE_MODE", "garbage")
    res = run_agent(KiroModel(cli="kiro-cli", runner=runner, timeout=60), "s", "u", [lookup], submit)
    assert res.outcome == "model-error" and "could not be read twice" in res.detail


def test_parse_takes_the_first_block_and_checks_its_shape():
    assert parse_kiro_reply('<kodoku-reply>\n{"text": "t", "calls": [{"name": "a", "input": {}}]}\n</kodoku-reply>'
                            ' [result of call 1: a] invented <kodoku-reply>{"calls": []}</kodoku-reply>') == \
        ("t", [{"name": "a", "input": {}}])
    assert parse_kiro_reply("\x1b[1m<kodoku-reply>{}</kodoku-reply>\x1b[0m") == ("", [])
    for bad, why in [("hello", "no <kodoku-reply>"), ("<kodoku-reply>[1]</kodoku-reply>", "object"),
                     ('<kodoku-reply>{"calls": [{"input": {}}]}</kodoku-reply>', "name"),
                     ('<kodoku-reply>{"calls": {"name": "a"}}</kodoku-reply>', "list"),
                     ("<kodoku-reply>{" + '"calls": [' + ",".join(['{"name": "a", "input": {}}'] * 21) + "]}"
                      "</kodoku-reply>", "at most 20")]:
        with pytest.raises(ValueError, match=why):
            parse_kiro_reply(bad)


def test_render_names_each_result_and_marks_errors():
    msgs = [{"role": "user", "content": "task"},
            {"role": "assistant", "content": [{"type": "text", "text": "go"},
                                              {"type": "tool_use", "id": "t1", "name": "read", "input": {"p": 1}},
                                              {"type": "tool_use", "id": "t2", "name": "grep", "input": {}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "file text"},
                                         {"type": "tool_result", "tool_use_id": "t2", "content": "bad pattern",
                                          "is_error": True}]}]
    r = render_conversation(msgs)
    assert r.index("<from-kodoku>\ntask") < r.index('"name": "read"') < r.index("[result of call 1: read]\nfile text")
    assert "[ERROR from call 2: grep]\nbad pattern" in r


def test_kiro_env_drops_secrets_but_keeps_kiros_own_key():
    env = kiro_env({"PATH": "p", "ANTHROPIC_API_KEY": "a", "AWS_SECRET_ACCESS_KEY": "b", "GITHUB_TOKEN": "c",
                    "AWS_SESSION_TOKEN": "d", "DB_PASSWORD": "e", "KIRO_API_KEY": "k", "USERPROFILE": "u"})
    assert env == {"PATH": "p", "KIRO_API_KEY": "k", "USERPROFILE": "u", "NO_COLOR": "1"}


def test_from_env_builds_kiro_and_explains_a_missing_cli(monkeypatch):
    monkeypatch.delenv("KODOKU_KIRO_CLI", raising=False)
    monkeypatch.setattr(llm.shutil, "which", lambda name: None)
    monkeypatch.setenv("LOCALAPPDATA", os.path.abspath("no-such-folder"))
    with pytest.raises(ValueError, match="kiro.dev/cli"):
        llm.from_env("kiro")
    monkeypatch.setenv("KODOKU_KIRO_CLI", os.path.abspath("kiro-cli"))
    m = llm.from_env("kiro", "claude-sonnet-4.5")
    assert m.provider == "kiro" and m.name == "claude-sonnet-4.5"
    with pytest.raises(ValueError, match="v2 or v3"):
        KiroModel(cli="k", engine="v9")


class _Done:
    def __init__(self, out, err=b"", code=0):
        self.stdout, self.stderr, self.returncode = out, err, code


def _reply(calls):
    return "<kodoku-reply>" + json.dumps({"text": "t", "calls": calls}) + "</kodoku-reply>"


def test_text_and_empty_outputs_and_warnings_about_other_things():
    one = [{"name": "a", "input": {}}]
    m = KiroModel(cli="k", runner=lambda cmd, **kw: _Done(_reply(one), None))  # str stdout, no stderr
    assert [c.name for c in m.turn("s", [{"role": "user", "content": "u"}], []).tool_calls] == ["a"]
    m = KiroModel(cli="k", runner=lambda cmd, **kw: _Done(_reply(one).encode(), b"warning: update available"))
    assert m.turn("s", [{"role": "user", "content": "u"}], []).tool_calls  # auto model: not a model change
    m = KiroModel(model="claude-x", cli="k",
                  runner=lambda cmd, **kw: _Done(_reply(one).encode(), b"warning: update available"))
    assert m.turn("s", [{"role": "user", "content": "u"}], []).tool_calls  # a warning that does not name the model
    m = KiroModel(cli="k", runner=lambda cmd, **kw: _Done(b"", b"", 1))
    with pytest.raises(ModelError, match="exited 1"):
        m.turn("s", [{"role": "user", "content": "u"}], [])


def test_twenty_calls_are_allowed_and_the_default_runner_ends_the_whole_tree():
    assert len(parse_kiro_reply(_reply([{"name": "a", "input": {}}] * 20))[1]) == 20
    import kodoku.proc as proc
    assert KiroModel(cli="k")._run is proc.run_limited


def test_agent_config_has_no_tools_and_no_mcp(fake):
    runner, calls = fake
    KiroModel(cli="kiro-cli", runner=runner, timeout=60).turn("s", [{"role": "user", "content": "hi"}], [])
    agent_file = Path(calls()[0]["cwd"]) / ".kiro" / "agents" / "kodoku-plain.json"
    first = calls()[0]
    assert first["tools"] == [] and first["mcp"] == {} and first["include_mcp_json"] is False
    assert not agent_file.exists()


def test_render_keeps_the_models_own_words_and_non_text_results():
    msgs = [{"role": "assistant", "content": [{"type": "text", "text": "I will look"},
                                              {"type": "tool_use", "id": "t1", "name": "read", "input": {}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": [{"k": 1}]}]}]
    r = render_conversation(msgs)
    assert '"text": "I will look"' in r and '[result of call 1: read]\n[{"k": 1}]' in r


@pytest.mark.skipif(sys.platform != "win32", reason="an open file blocks deletion only on Windows")
def test_a_folder_windows_cannot_delete_does_not_hide_the_real_error():
    held = []

    def runner(cmd, cwd, **kw):
        held.append(open(os.path.join(cwd, "still-open.log"), "w"))  # a child that was killed but holds a file
        return _Done(b"", b"boom", 3)
    try:
        with pytest.raises(ModelError, match="exited 3: boom"):
            KiroModel(cli="k", runner=runner).turn("s", [{"role": "user", "content": "u"}], [])
    finally:
        import shutil
        for f in held:
            f.close()
            shutil.rmtree(os.path.dirname(f.name), ignore_errors=True)  # the folder the test kept open


def test_the_per_user_install_folder_is_found(tmp_path, monkeypatch):
    exe = tmp_path / "Kiro-Cli" / "kiro-cli.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"")
    monkeypatch.delenv("KODOKU_KIRO_CLI", raising=False)
    monkeypatch.setattr(llm.shutil, "which", lambda name: None)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert KiroModel().cli == str(exe)


def test_haiku_runs_without_server_side_fallbacks():
    from kodoku.llm import AnthropicModel
    assert AnthropicModel(client=object(), model="claude-haiku-5-5").fallbacks is False
    assert AnthropicModel(client=object(), model="claude-haiku-5-5").settings["fallbacks"] is False
    assert AnthropicModel(client=object(), model="claude-sonnet-5-5").fallbacks is True


def test_old_tool_output_is_masked_but_the_task_and_recent_turns_are_not():
    from kodoku.llm import KIRO_MASK_OVER, render_conversation, tool_turn
    big = "x" * 5000  # real dossier items and plan sections run to thousands of characters
    msgs = [{"role": "user", "content": "THE TASK " + big}]
    for i in range(6):
        t = tool_turn(("get_item", {"id": f"ID-{i}", "pad": big}))
        msgs.append({"role": "assistant", "content": t.content})
        msgs.append({"role": "user", "content": [{"type": "tool_result", "tool_use_id": t.tool_calls[0].id,
                                                  "content": f"RESULT-{i} " + big}]})
    full = render_conversation(msgs, keep_recent=len(msgs))
    short = render_conversation(msgs, keep_recent=4)
    assert "THE TASK " + big in short                      # the task is never masked
    assert "RESULT-5 " + big in short and "RESULT-4 " + big in short  # the last 4 messages are whole
    assert "RESULT-0" not in short and "RESULT-3" not in short
    assert short.count("left out to keep the request short") == 8  # 4 old results and 4 old call inputs
    assert len(short) < len(full) / 2
    small = [{"role": "user", "content": "task"}, {"role": "assistant", "content": tool_turn(("a", {})).content},
             {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "x", "content": "accepted"}]}]
    assert render_conversation(small, keep_recent=0) == render_conversation(small, keep_recent=10)  # short stays


def test_the_frame_asks_for_short_replies():
    from kodoku.llm import KIRO_CALLS_ASKED, KIRO_FRAME, KIRO_INPUT_ASKED, KIRO_MAX_CALLS
    text = KIRO_FRAME.format(system="s", tools="[]", conversation="c", retry="", max_calls=KIRO_CALLS_ASKED,
                             max_input=KIRO_INPUT_ASKED)
    assert f"at most {KIRO_CALLS_ASKED} calls and about {KIRO_INPUT_ASKED} characters" in text
    assert KIRO_CALLS_ASKED < KIRO_MAX_CALLS  # a reply a little over what was asked is still run, not lost


def whoami(base: str, bonus: str) -> bytes:
    """The line as kiro-cli 3.8 writes it (2026-12-02) with a Kiroween bonus: the bonus has no precise figure."""
    return ("2026-12-02T13:10:00Z DEBUG usage_breakdown_list: Some([UsageBreakdown { resource_type: Some(Credit), "
            f"current_usage: 36, current_usage_with_precision: Some({base}), usage_limit: 50, "
            "usage_limit_with_precision: Some(50.0), free_trial_info: None, bonuses: Some([Bonus { bonus_code: "
            '"kiroween2-6-x", display_name: "kiroween2-6", description: "bonus code for kiroween2-6", status: Active, '
            "expires_at: 2027-01-01T08:00:00Z, redeemed_at: Some(2026-12-02T12:59:03.802Z), "
            f"current_usage: {bonus}, usage_limit: 4000.0, bonus_type: None }}]), overage_credits: Some([]) }}]), "
            "subscription_info: x\n").encode()


def test_kiro_credits_are_read_from_the_cli_and_bonus_credits_count():
    from kodoku.llm import kiro_credits_used
    seen = []

    def runner(cmd, **kw):
        seen.append(cmd)
        return _Done(whoami("13.6", "2.5"), b"")
    assert kiro_credits_used("k", runner) == pytest.approx(16.1)
    # /usage was asked first, could not be read (this runner answers everything with whoami), and is not asked again
    assert seen == [["k", "chat", "--no-interactive", "/usage"], ["k", "whoami", "-vvvv"]]
    # a bonus written with precision, as a later Kiro may, counts the same
    precise = whoami("13.6", "0").replace(b"current_usage: 0, usage_limit: 4000",
                                          b"current_usage_with_precision: Some(2.5), usage_limit: 4000")
    assert kiro_credits_used("k", lambda cmd, **kw: _Done(precise, b"")) == pytest.approx(16.1)
    unreadable = whoami("13.6", "0").replace(b"current_usage: 0, usage_limit: 4000", b"usage_limit: 4000")
    assert kiro_credits_used("k", lambda cmd, **kw: _Done(unreadable, b"")) is None  # a bonus never reads as zero
    assert kiro_credits_used("k", lambda cmd, **kw: _Done(b"Logged in", b"")) is None  # unknown is never zero
    assert kiro_credits_used(None) is None


def test_the_kiro_cap_stops_before_the_credit_limit_and_the_reply_limit():
    from kodoku.llm import KiroCap, ModelError, ScriptedModel, tool_turn
    used = iter([10.0, 10.0, 11.0, 60.0, 61.0, 106.0])  # at start, then before and after each reply
    inner = ScriptedModel([tool_turn(("a", {}))] * 5)
    inner.cli = "k"
    cap = KiroCap(inner, cap=100, max_turns=10, read=lambda: next(used))
    cap.reply_cap = 1000.0  # this test is about the run's cap; the one-reply cap is tested on its own
    cap.turn("s", [{"role": "user", "content": "x"}], [])
    cap.turn("s", [{"role": "user", "content": "x"}], [])  # 50 used: fine
    with pytest.raises(ModelError, match="Kiro credit cap reached: 96.0 of 100"):
        cap.turn("s", [{"role": "user", "content": "x"}], [])  # 96 used: within the margin, nothing is sent
    assert len(inner.calls) == 2
    blind = KiroCap(inner, cap=100, max_turns=1, read=lambda: None)  # credits unreadable: the reply limit holds
    blind.turn("s", [{"role": "user", "content": "x"}], [])
    with pytest.raises(ModelError, match="reply limit reached"):
        blind.turn("s", [{"role": "user", "content": "x"}], [])
    with pytest.raises(ValueError):
        KiroCap(inner, cap=0, max_turns=1, read=lambda: None)


def test_from_env_puts_the_cap_on_kiro(monkeypatch):
    from kodoku.llm import KiroCap, from_env
    monkeypatch.setenv("KODOKU_MAX_KIRO_CREDITS", "40")
    monkeypatch.setenv("KODOKU_KIRO_CLI", "definitely-not-installed-kiro")
    m = from_env("kiro")
    assert isinstance(m, KiroCap) and m.cap == 40 and m.settings["credit_cap"] == 40 and m.provider == "kiro"


def test_the_kiro_cap_holds_back_running_replies_and_recovers_a_late_first_reading():
    import threading
    from kodoku.llm import KiroCap, ModelError, ScriptedModel, tool_turn
    started, go = threading.Event(), threading.Event()

    def slow(*a):
        started.set()
        go.wait(10)
        return tool_turn(("a", {}))
    cap = KiroCap(type("M", (), {"provider": "kiro", "name": "m", "settings": {}, "cli": "k", "turn": staticmethod(slow)})(),
                  cap=2 * KiroCap.MARGIN, max_turns=9, read=lambda: 10.0)
    t = threading.Thread(target=lambda: cap.turn("s", [], []))
    t.start()
    started.wait(10)
    with pytest.raises(ModelError, match="credit cap"):  # a margin held back for the running reply, one for this one
        cap.turn("s", [], [])
    go.set()
    t.join()
    reads = iter([None, None, 50.0, 145.0])  # unreadable at the start and before the first reply
    m = ScriptedModel([tool_turn(("a", {}))] * 3)
    m.cli = "k"
    late = KiroCap(m, cap=100, max_turns=9, read=lambda: next(reads))
    late.turn("s", [], [])
    with pytest.raises(ModelError, match="95.0 of 100"):
        late.turn("s", [], [])


def test_one_dear_reply_stops_the_run():
    from kodoku.llm import KiroCap, ModelError, ScriptedModel, tool_turn
    used = iter([10.0, 10.0, 10.4, 10.4, 13.0])  # at start, then before and after each reply
    inner = ScriptedModel([tool_turn(("a", {}))] * 3)
    inner.cli = "k"
    cap = KiroCap(inner, cap=100, max_turns=10, read=lambda: next(used))
    cap.turn("s", [], [])  # 0.4 credits: fine
    cap.turn("s", [], [])  # 2.6 credits: more than one reply may cost, so nothing further is sent
    with pytest.raises(ModelError, match="one reply cost 2.60 credits, more than 1.5"):
        cap.turn("s", [], [])
    assert len(inner.calls) == 2


def test_reading_work_goes_to_the_cheaper_kiro_model_under_the_same_cap(fake, monkeypatch):
    from kodoku.llm import KiroCap, KiroReader, ScriptedModel, for_reading
    runner, calls = fake
    inner = KiroModel(model="claude-sonnet-4.5", cli="kiro-cli", runner=runner, timeout=60)
    cap = KiroCap(inner, cap=100, max_turns=10, read=lambda: 10.0)
    reader = for_reading(cap)
    assert isinstance(reader, KiroReader) and reader.name == "claude-haiku-4.5" and reader.provider == "kiro"
    assert reader.settings["model"] == "claude-haiku-4.5" and reader.uses_native == cap.uses_native
    reader.turn("s", [{"role": "user", "content": "hi"}], [])
    cap.turn("s", [{"role": "user", "content": "hi"}], [])
    first, second = calls()
    assert first["argv"][-2:] == ["--model", "claude-haiku-4.5"] and second["argv"][-2:] == ["--model", "claude-sonnet-4.5"]
    assert cap.turns == 2 and inner.name == "claude-sonnet-4.5"  # one reply count; the run's model is untouched
    monkeypatch.setenv("KODOKU_KIRO_READ_MODEL", "same")
    assert for_reading(cap) is cap
    monkeypatch.delenv("KODOKU_KIRO_READ_MODEL")
    plain = ScriptedModel([])
    assert for_reading(plain) is plain and for_reading(None) is None  # only Kiro is routed


def test_a_session_that_loaded_a_tool_may_think_aloud_but_one_that_never_calls_is_ended():
    from kodoku.llm import KIRO_FIRST_CHARS, _SessionStream

    def chunk(text):
        return json.dumps({"type": "sessionUpdate", "data": {"update": {
            "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}}}}).encode()
    call = json.dumps({"type": "sessionUpdate", "data": {"update": {"sessionUpdate": "tool_call", "title": "load_resource"}}}).encode()
    silent = _SessionStream()
    assert any(silent.feed(chunk("x" * 500)) for _ in range(KIRO_FIRST_CHARS // 500 + 1))  # no tool: ended early
    loaded = _SessionStream()
    loaded.feed(chunk("I'll load the submit tool."))
    loaded.feed(call)  # Kiro loading a Kodoku tool shows the tools reached the model
    assert not any(loaded.feed(chunk("x" * 500)) for _ in range(KIRO_FIRST_CHARS // 500 + 1))


def test_a_second_session_is_told_why_the_last_submit_was_refused(monkeypatch):
    from kodoku.agent import Budget, Tool, run_agent
    monkeypatch.setenv("KODOKU_MAX_KIRO_SESSIONS", "2")
    asked = []

    class Fake:
        uses_native, provider, name = True, "kiro", "fake"

        def native(self, system, user, specs, on_call, stop, on_wait):
            asked.append(user)
            on_call("submit", {"x": 1 if len(asked) == 1 else 2})
            return "done"
    submit = Tool("submit", "s", {"type": "object", "properties": {"x": {"type": "integer"}}}, lambda _: "")
    res = run_agent(Fake(), "sys", "do it", [], submit, check_submit=lambda a: ["x must be 2"] if a["x"] != 2 else [],
                    budget=Budget(max_turns=10))
    assert res.outcome == "submitted" and asked[0] == "do it"
    assert asked[1].startswith("do it") and "Its last submit was not accepted:" in asked[1] and "x must be 2" in asked[1]


USAGE = (b"\x1b[1mEstimated Usage\x1b[0m | resets on 2027-01-01 | KIRO FREE\nBonus credits\n"
         b"kiroween2-6: 542.52/4000 credits used, expires in 29 days\n"
         b"Credits (36.91 of 50 covered in plan), 73.8%\nManage your plan at https://app.kiro.dev/account/usage\n")


def test_kiro_credits_come_from_the_usage_report_first_and_any_line_it_cannot_read_makes_them_unknown():
    from kodoku.llm import _usage_report, kiro_credits_used
    seen = []

    def runner(cmd, **kw):
        seen.append((cmd, bool(kw.get("cwd"))))
        return _Done(USAGE if "/usage" in cmd else whoami("1", "1"), b"")
    assert kiro_credits_used("usage-cli", runner) == pytest.approx(579.43)
    assert seen == [(["usage-cli", "chat", "--no-interactive", "/usage"], True)]  # run in an empty folder
    report = USAGE.decode()
    assert _usage_report(report) == pytest.approx(579.43)
    # an overage line, a new kind of credit, or no plan line at all: unknown, never a smaller number
    assert _usage_report(report + "Overage: 12.5 credits ($0.50)\n") is None
    assert _usage_report(report.replace("Credits (36.91 of 50 covered in plan), 73.8%\n", "")) is None
    # a reply from the model instead of the report (a later CLI that no longer knows /usage): fall back for good
    asked = []

    def chatty(cmd, **kw):
        asked.append(cmd[1])
        return _Done(b"I can help you check usage!" if "/usage" in cmd else whoami("13.6", "2.5"), b"")
    assert kiro_credits_used("chatty-cli", chatty) == pytest.approx(16.1)
    assert kiro_credits_used("chatty-cli", chatty) == pytest.approx(16.1)
    assert asked == ["chat", "whoami", "whoami"]

