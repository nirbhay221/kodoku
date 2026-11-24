"""Burn's gates on their own: evidence is required, organ code runs outside pytest, hangs end."""

import time

from kodoku.burn import burn, mutants, run_tests

CONTRACT = {"organ": "t", "rules": ["T-R-001"], "tools": [{
    "name": "echo", "description": "echo", "read_only": True, "needs_confirmation": False, "rules": ["T-R-001"],
    "input_schema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"],
                     "additionalProperties": False},
    "output_schema": {"type": "object"}}]}

HEAD = "from hypothesis import given, strategies as st\nfrom harness import Rejected, new_organ\n\n"
TESTS = HEAD + '''@given(st.text())
def test_t_r_001_echoes(text):
    assert new_organ().call("echo", text=text) == {"text": text}
'''


def test_no_mutants_is_no_evidence():
    report = burn(CONTRACT, 'def echo(store, *, text):\n    return {"text": text}\n', TESTS, ["T-R-001"],
                  mutant_limit=0)
    assert report.tests_pass and report.mutation_score is None
    assert not report.passed


def test_mutation_reaches_returns_raises_writes_and_normalizing():
    src = ('def f(store, *, name):\n'
           '    """Not a mutation site."""\n'
           '    if name.strip() == "":\n'
           '        raise ValueError("blank")\n'
           '    store.put("P", {"name": name, "live": True})\n'
           '    return {"n": len(name) + 1}\n')
    labels = " | ".join(label for label, _ in mutants(src, 99))
    for wanted in ("line 3: .strip() removed", "line 4: raise removed", "line 5: call removed",
                   "line 5: True -> False", "line 6: return value removed", "line 6: Add -> Sub"):
        assert wanted in labels
    assert "line 2:" not in labels


def test_organ_code_runs_outside_pytest_without_its_environment(monkeypatch):
    monkeypatch.setenv("KODOKU_FAKE_KEY", "not-for-organs")
    impl = ('import os\n\ndef echo(store, *, text):\n'
            '    return {"pid": os.getpid(), "env": sorted(k.upper() for k in os.environ)}\n')
    tests = ('import os\nfrom harness import new_organ\n\n'
             'def test_t_r_001_isolated():\n'
             '    got = new_organ().call("echo", text="x")\n'
             '    assert got["pid"] != os.getpid()\n'
             '    assert not {"PATH", "USERPROFILE", "KODOKU_FAKE_KEY"} & set(got["env"])\n'
             '    assert "KODOKU_FAKE_KEY" not in os.environ\n'
             '    assert os.environ.get("USERPROFILE", "") in ("", os.getcwd())\n')
    result = run_tests(CONTRACT, impl, tests, timeout=60)
    assert result.ok and all(result.tests.values()), result.detail


def test_each_organ_has_its_own_store():
    impl = 'def echo(store, *, text):\n    store.put("P", {"t": text})\n    return {"n": len(store.all("P"))}\n'
    tests = HEAD + '''def test_t_r_001_fresh():
    a, b = new_organ(), new_organ()
    assert a.call("echo", text="1") == {"n": 1}
    assert b.call("echo", text="2") == {"n": 1}
    assert a.call("echo", text="3") == {"n": 2}
'''
    result = run_tests(CONTRACT, impl, tests, timeout=60)
    assert result.ok and all(result.tests.values()), result.detail


def test_a_hanging_tool_fails_fast():
    impl = "def echo(store, *, text):\n    while True:\n        pass\n"
    started = time.monotonic()
    result = run_tests(CONTRACT, impl, TESTS, timeout=90)
    assert result.ok and not any(result.tests.values()), result.detail
    assert time.monotonic() - started < 40
