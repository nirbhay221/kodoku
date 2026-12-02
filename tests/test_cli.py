

def test_agent_time_budgets_fit_the_backend(monkeypatch):
    import argparse
    from kodoku.cli import API_MINUTES, KIRO_MINUTES, _seconds
    monkeypatch.delenv("KODOKU_PROVIDER", raising=False)
    a = lambda **kw: argparse.Namespace(**{"provider": None, "minutes": None, **kw})  # noqa: E731
    assert _seconds(a()) == API_MINUTES * 60 and _seconds(a(), 10) == 600
    assert _seconds(a(provider="kiro")) == KIRO_MINUTES * 60  # a Kiro reply alone can take 30 minutes
    monkeypatch.setenv("KODOKU_PROVIDER", "kiro")
    assert _seconds(a()) == KIRO_MINUTES * 60 and _seconds(a(), 10) == KIRO_MINUTES * 60
    assert _seconds(a(minutes=5)) == 300  # an explicit limit always wins


def test_every_model_command_parses_with_its_time_option():
    from kodoku.cli import main
    import pytest as _p
    for argv in (["judge", "x", "--minutes", "30"], ["answer", "x", "--by", "C", "--approve", "--minutes", "3"],
                 ["raise", "x", "--minutes", "30"], ["automate", "x", "--minutes", "5"], ["ask", "x", "q", "--minutes", "5"],
                 ["drain", "j.yaml", "--assess-minutes", "60"]):
        with _p.raises(SystemExit) as e:
            main(argv + ["--help"])
        assert e.value.code == 0, argv
