import json
import threading

import pytest

from kodoku import llm
from kodoku.llm import ModelError, SpendCap, Turn, turn_cost


class Fake:
    provider, settings = "anthropic", {}

    def __init__(self, name="claude-haiku-5-5", usage=None):
        self.name = name
        self.calls = 0
        self.usage = usage or {"input_tokens": 200_000, "output_tokens": 0}  # long tier: $0.10

    def turn(self, system, messages, tools):
        self.calls += 1
        return Turn([], "", [], "end_turn", dict(self.usage))


def test_prices_follow_the_list_and_the_long_prompt_tier():
    assert turn_cost("claude-haiku-5-5", {"input_tokens": 50_000, "output_tokens": 1_000_000}) == pytest.approx(0.505)
    assert turn_cost("claude-haiku-5-5", {"input_tokens": 1_000_000, "output_tokens": 1_000_000}) == pytest.approx(3.0)
    assert turn_cost("claude-haiku-5-5", {"input_tokens": 100_000}) == pytest.approx(0.01)
    assert turn_cost("claude-haiku-5-5", {"input_tokens": 100_001}) == pytest.approx(100_001 * 0.50 / 1e6)
    long = {"input_tokens": 1_000, "cache_read_input_tokens": 150_000, "output_tokens": 10_000}
    assert turn_cost("claude-haiku-5-5", long) == pytest.approx((1_000 * 0.5 + 150_000 * 0.05 + 10_000 * 2.5) / 1e6)
    assert turn_cost("claude-sonnet-5-5", {"cache_creation_input_tokens": 1_000_000}) == pytest.approx(2.5)
    assert turn_cost("anthropic.claude-opus-5-5", {"output_tokens": 1_000_000}) == pytest.approx(20.0)
    with pytest.raises(ValueError, match="no price"):
        turn_cost("claude-mystery", {})


def test_the_cap_stops_before_the_limit_and_keeps_a_ledger(tmp_path):
    ledger = str(tmp_path / "spend.json")
    m = SpendCap(Fake(), 1.0, ledger)  # each turn costs $0.10; a worst case turn costs $0.26
    assert m.margin == pytest.approx(0.26)
    for _ in range(8):
        m.turn("", [], [])
    assert m.spent() == pytest.approx(0.8)
    with pytest.raises(ModelError, match="spending cap reached"):
        m.turn("", [], [])  # 0.80 spent + 0.26 is not below the cap
    assert m.inner.calls == 8
    assert json.loads(open(ledger).read())["usd"] == pytest.approx(0.8)


def test_turns_still_running_are_held_back_and_a_broken_turn_is_counted(tmp_path):
    started, go = threading.Event(), threading.Event()

    class Slow(Fake):
        def turn(self, *a):
            started.set()
            go.wait(10)
            return super().turn(*a)
    m = SpendCap(Slow(), 0.5, str(tmp_path / "a.json"))  # room for one worst case turn, not two
    t = threading.Thread(target=lambda: m.turn("", [], []))
    t.start()
    started.wait(10)
    with pytest.raises(ModelError, match="cap reached"):
        m.turn("", [], [])
    go.set()
    t.join()
    assert m.inner.calls == 1

    class Broken(Fake):
        sent = True

        def turn(self, *a):
            e = ModelError("stream broke")
            e.sent = self.sent
            raise e
    b = SpendCap(Broken(), 5, str(tmp_path / "b.json"))
    with pytest.raises(ModelError):
        b.turn("", [], [])
    assert b.spent() == pytest.approx(0.26)  # it may have been billed
    b.inner.sent = False
    with pytest.raises(ModelError):
        b.turn("", [], [])
    assert b.spent() == pytest.approx(0.26)  # refused with a status: nothing was


def test_a_stream_that_breaks_half_way_is_a_model_error():
    class Client:
        class messages:
            @staticmethod
            def stream(**kw):
                raise RuntimeError("peer closed connection")
    with pytest.raises(ModelError, match="peer closed"):
        llm.AnthropicModel(client=Client(), model="claude-haiku-5-5").turn("s", [], [])


def test_the_ledger_carries_over_between_commands(tmp_path):
    ledger = str(tmp_path / "spend.json")
    SpendCap(Fake(), 10.0, ledger).turn("", [], [])
    again = SpendCap(Fake(), 10.0, ledger)
    assert again.spent() == pytest.approx(0.1)


def test_parallel_agents_are_all_counted(tmp_path):
    m = SpendCap(Fake(usage={"input_tokens": 10_000}), 100.0, str(tmp_path / "spend.json"))
    ts = [threading.Thread(target=lambda: [m.turn("", [], []) for _ in range(20)]) for _ in range(8)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert m.spent() == pytest.approx(160 * 0.001)


def test_unpriced_models_and_bad_caps_are_refused_up_front(tmp_path):
    with pytest.raises(ValueError, match="no price"):
        SpendCap(Fake(name="claude-mystery"), 5.0, str(tmp_path / "s.json"))
    with pytest.raises(ValueError, match="above zero"):
        SpendCap(Fake(), 0, str(tmp_path / "s.json"))


def test_from_env_applies_the_cap(tmp_path, monkeypatch):
    monkeypatch.setenv("KODOKU_MAX_USD", "7")
    monkeypatch.setenv("KODOKU_SPEND_FILE", str(tmp_path / "s.json"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    m = llm.from_env("anthropic", "claude-haiku-5-5", "medium")
    assert isinstance(m, SpendCap) and m.cap == 7.0 and m.settings["cap_usd"] == 7.0
    monkeypatch.delenv("KODOKU_MAX_USD")
    assert not isinstance(llm.from_env("anthropic", "claude-haiku-5-5", "medium"), SpendCap)
