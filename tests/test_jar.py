import pytest

from kodoku.jar import JarError, load_jar, normalize_repo, repo_problem

GOOD = """
field: crisis-response
organs:
  - id: personfinder
    repo: https://github.com/google/personfinder
    license: Apache-2.0
  - id: smssync
    repo: https://github.com/ushahidi/SMSSync
    commit: "0123456789abcdef0123456789abcdef01234567"
    exclude: [system/, "*.min.js"]
"""


def write(tmp_path, text, name="jar.yaml"):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


def problems(tmp_path, text):
    with pytest.raises(JarError) as e:
        load_jar(write(tmp_path, text))
    return "\n".join(e.value.problems)


def test_good_jar(tmp_path):
    jar = load_jar(write(tmp_path, GOOD))
    assert jar.field == "crisis-response"
    assert [o.id for o in jar.organs] == ["personfinder", "smssync"]
    assert jar.organs[1].commit == "0123456789abcdef0123456789abcdef01234567"
    assert jar.organs[1].exclude == ("system/", "*.min.js")


def test_real_crisis_jar_is_valid():
    from pathlib import Path
    jar = load_jar(Path(__file__).resolve().parents[1] / "jar" / "crisis.yaml")
    assert len(jar.organs) == 7


def test_bom_is_accepted(tmp_path):
    p = tmp_path / "jar.yaml"
    p.write_bytes(b"\xef\xbb\xbf" + GOOD.encode())
    assert load_jar(p).field == "crisis-response"


@pytest.mark.parametrize("text, expect", [
    ("", "empty"),
    ("field: x\nfield: y\norgans: []\n", "duplicate key"),
    ("a: &x [1]\nb: *x\n", "aliases"),
    ("field: x\norgans: []\n", "should be non-empty"),
    ("field: x\norgans:\n  - id: a\n    repo: https://github.com/a/b\n    colour: red\n", "colour"),
    ("field: Crisis Response\norgans:\n  - id: a\n    repo: https://github.com/a/b\n", "field"),
    ("field: x\norgans:\n  - id: ../../etc\n    repo: https://github.com/a/b\n", "organs/0/id"),
    ("field: x\norgans:\n  - id: a\n    repo: https://github.com/a/b\n    commit: 1234567890\n", "quote the value"),
    ("field: x\norgans:\n  - id: a\n    repo: https://github.com/a/b\n    commit: abc123\n", "does not match"),
    ("field: x\norgans:\n  - id: a\n    repo: https://github.com/a/b\n    commit: \"0123456789ABCDEF0123456789ABCDEF01234567\"\n", "does not match"),
])
def test_schema_and_yaml_problems(tmp_path, text, expect):
    assert expect in problems(tmp_path, text)


def test_duplicate_ids_and_repos_are_reported_together(tmp_path):
    text = """
field: x
organs:
  - id: a
    repo: https://github.com/Ushahidi/SMSSync.git
  - id: a
    repo: https://github.com/ushahidi/smssync/
"""
    msg = problems(tmp_path, text)
    assert "duplicate id 'a'" in msg
    assert "same repository as organs/0" in msg


def test_too_many_organs(tmp_path):
    organs = "".join(f"  - id: o{i}\n    repo: https://github.com/a/r{i}\n" for i in range(51))
    assert "too long" in problems(tmp_path, "field: x\norgans:\n" + organs)


def test_oversized_file(tmp_path):
    assert "larger than" in problems(tmp_path, "#" * 300_000)


def test_bad_exclude(tmp_path):
    text = "field: x\norgans:\n  - id: a\n    repo: https://github.com/a/b\n    exclude: ['../x', '/abs', 'a\\\\b']\n"
    msg = problems(tmp_path, text)
    assert msg.count("must be a relative path pattern") == 3


@pytest.mark.parametrize("url, bad", [
    ("https://github.com/google/personfinder", None),
    ("http://github.com/a/b", "https"),
    ("git@github.com:a/b.git", "https"),
    ("ssh://github.com/a/b", "https"),
    ("file:///etc/passwd", "https"),
    ("https://user:pass@github.com/a/b", "credentials"),
    ("https://token@github.com/a/b", "credentials"),
    ("https://github.com/a/b?x=1", "query"),
    ("https://github.com/a/b#frag", "query"),
    ("https://localhost/a/b", "host"),
    ("https://github.com/", "path"),
    ("https://github.com/a/../b", "'..'"),
    ("https://github.com/a/b c", "whitespace"),
    ("https://github.com/a/b\nhttps://evil.example/x", "whitespace"),
])
def test_repo_url_rules(url, bad):
    why = repo_problem(url)
    if bad is None:
        assert why is None
    else:
        assert why is not None and bad in why


def test_normalize_repo():
    assert normalize_repo("https://GitHub.com/A/B.git/") == normalize_repo("https://github.com/a/b")
