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
    writes = {**CONTRACT, "tools": [{**CONTRACT["tools"][0], "read_only": False}]}
    result = run_tests(writes, impl, tests, timeout=60)
    assert result.ok and all(result.tests.values()), result.detail


def test_a_hanging_tool_fails_fast():
    impl = "def echo(store, *, text):\n    while True:\n        pass\n"
    started = time.monotonic()
    result = run_tests(CONTRACT, impl, TESTS, timeout=90)
    assert result.ok and not any(result.tests.values()), result.detail
    assert time.monotonic() - started < 40


def test_code_fitted_to_the_inputs_it_saw_is_refused():
    """The implementer sees the tests run on fixed inputs. Code that stores those inputs passes them all."""
    impl = "def echo(store, *, text):\n    return {'text': text}\n"
    # the same test text both times: Hypothesis picks its fixed inputs from the test's own source
    test = """@given(st.text(max_size=8))
def test_t_r_001_echo(text):
    out = new_organ().call("echo", text=text)
    assert out == {"text": text}
"""
    tests = HEAD + test
    assert run_tests(CONTRACT, impl, tests, timeout=60).ok
    # what a run really sends, written to a file in its throwaway folder
    spy = HEAD + """import json
SEEN, real = [], new_organ

class Spy:
    def call(self, tool, **args):
        SEEN.append(args["text"])
        return real().call(tool, **args)

new_organ = Spy
""" + test + """
def test_t_r_001_show():
    open("seen.json", "w").write(json.dumps(SEEN))
"""

    def seen(seed=None):
        import json
        import shutil
        from types import SimpleNamespace

        import kodoku.burn as B
        keep, real = [], B.shutil
        B.shutil = SimpleNamespace(rmtree=lambda p, **kw: keep.append(p))
        try:
            run_tests(CONTRACT, impl, spy, timeout=60, seed=seed)
        finally:
            B.shutil = real
        got = set(json.loads((keep[0] / "seen.json").read_text()))
        shutil.rmtree(keep[0], ignore_errors=True)
        return got
    fixed, fresh = seen(), seen(7)
    assert fixed == seen() and fresh == seen(7)          # both repeat exactly
    assert len(fresh - fixed) > 20                       # and the fresh run really sends other inputs
    fitted = f"KNOWN = {ascii(sorted(fixed))}\ndef echo(store, *, text):\n    return {{'text': text if text in KNOWN else ''}}\n"
    r = run_tests(CONTRACT, fitted, tests, timeout=60)
    assert r.ok and all(r.tests.values()), r.detail      # it passes everything the implementer can see
    rep = burn(CONTRACT, fitted, tests, ["T-R-001"], mutant_limit=3, threshold=0.1, timeout=60)
    assert not rep.passed and "inputs the implementer had not seen" in rep.contract_problems[0]


def test_a_skipped_test_proves_nothing():
    tests = HEAD + "import pytest\n" + """@given(st.text())
def test_t_r_001_a(text):
    assert new_organ().call("echo", text=text) == {"n": 1}

def test_t_r_001_b():
    pytest.skip("not today")

@pytest.mark.xfail
def test_t_r_001_c():
    assert False
"""
    r = run_tests(CONTRACT, "def echo(store, *, text):\n    return {'n': 1}\n", tests, timeout=60)
    assert r.tests == {"test_t_r_001_a": True, "test_t_r_001_b": False, "test_t_r_001_c": False}


def test_a_mutant_run_that_broke_is_not_evidence(monkeypatch):
    import kodoku.burn as B
    real = B.run_tests

    def flaky(contract, impl, tests, timeout=180, seed=None):
        if impl != IMPL_OK and "NotImplementedError" not in impl:
            return B.RunResult(False, detail="the disk was full")
        return real(contract, impl, tests, timeout, seed)
    IMPL_OK = "def echo(store, *, text):\n    if text == 'no':\n        return {'n': 2}\n    return {'n': 1}\n"
    tests = HEAD + """@given(st.text())
def test_t_r_001_a(text):
    assert new_organ().call("echo", text=text) == {"n": 2 if text == "no" else 1}
"""
    monkeypatch.setattr(B, "run_tests", flaky)
    rep = B.burn(CONTRACT, IMPL_OK, tests, ["T-R-001"], mutant_limit=4, timeout=60)
    assert rep.mutants_total == 0 and rep.mutation_score is None and not rep.passed


def test_a_survivor_is_described_by_its_function_and_its_line():
    from kodoku.burn import describe_survivor
    src = "X = 1\n\nclass A:\n    def go(self, v):\n        if v is not None:\n            return v\n\ndef save(store, r):\n    store.put('r', r)\n"
    assert describe_survivor(src, "line 5: IsNot -> Is") == "in A.go: `if v is not None:` with IsNot -> Is still passed every test"
    assert describe_survivor(src, "line 9: call removed") == "in save: `store.put('r', r)` with call removed still passed every test"
    assert describe_survivor(src, "line 1: 1 -> 2") == "in module level: `X = 1` with 1 -> 2 still passed every test"
    assert describe_survivor(src, "odd label") == "odd label" and "`?`" in describe_survivor(src, "line 99: x -> y")
