import pytest

from kodoku.gitrepo import TreeEntry
from kodoku.index import classify, count_lines, excluded, index_source, is_minified, language_of


def defs(fi):
    return [(d["kind"], d["name"], d["start_line"], d["end_line"]) for d in fi.definitions]


def test_python2_code_parses():
    fi = index_source("a.py", "python", b'print "old"\nclass A:\n    def m(self):\n        pass\n')
    assert not fi.parse_errors
    assert ("class", "A", 2, 4) in defs(fi)
    assert ("function", "m", 3, 4) in defs(fi)


@pytest.mark.parametrize("lang, src, expected", [
    ("php", b"<?php\nclass Report {\n  public function save() {}\n}\n", ("class", "Report", 2, 4)),
    ("java", b"class Sms {\n  void send() {}\n}\n", ("method", "send", 2, 2)),
    ("javascript", b"function a(){\n}\n", ("function", "a", 1, 2)),
    ("ruby", b"class K\n  def go\n  end\nend\n", ("method", "go", 2, 3)),
])
def test_each_language(lang, src, expected):
    assert expected in defs(index_source("f", lang, src))


def test_crlf_line_numbers_match_editor():
    fi = index_source("a.py", "python", b"x = 1\r\n\r\ndef f():\r\n    return 1\r\n")
    assert defs(fi) == [("constant", "x", 1, 1), ("function", "f", 3, 4)]
    assert fi.lines == 4


def test_non_utf8_source_still_indexes():
    fi = index_source("a.php", "php", b"<?php\n// caf\xe9\nfunction f() {}\n")
    assert ("function", "f", 3, 3) in defs(fi)


def test_syntax_error_is_flagged_not_raised():
    fi = index_source("a.py", "python", b"def broken(:\n    pass\n")
    assert fi.parse_errors


def test_empty_file():
    fi = index_source("a.py", "python", b"")
    assert fi.lines == 0 and fi.definitions == []


@pytest.mark.parametrize("data, n", [
    (b"", 0), (b"a", 1), (b"a\n", 1), (b"a\nb", 2), (b"a\r\nb\r\n", 2), (b"\n", 1), (b"\n\n", 2),
])
def test_count_lines(data, n):
    assert count_lines(data) == n


@pytest.mark.parametrize("path, lang", [
    ("a/b.py", "python"), ("X.PHP", "php"), ("t.phtml", "php"), ("m.mjs", "javascript"),
    ("Rakefile.rake", "ruby"), ("README", None), (".py", None), ("a.inc", None), ("a.ts", None),
])
def test_language_of(path, lang):
    assert language_of(path) == lang


def test_excluded_patterns():
    assert excluded("system/core/a.php", ("system/",))
    assert excluded("app/system/a.php", ("system/",))
    assert not excluded("mysystem/a.php", ("system/",))
    assert excluded("web/js/x.min.js", ("*.min.js",))
    assert not excluded("a.php", ())


def entry(path, size=10, ok=True):
    return TreeEntry(path, ok, "100644", "blob", "0" * 40, size)


@pytest.mark.parametrize("e, ex, reason", [
    (entry("a.py"), (), None),
    (entry("bad\\377.py", ok=False), (), "undecodable-path"),
    (entry("system/a.php"), ("system/",), "excluded-by-jar"),
    (entry("logo.png"), (), "unsupported-language"),
    (entry("node_modules/x/i.js"), (), "vendored"),
    (entry("lib/Vendor/x.php"), (), "vendored"),
    (entry("big.py", size=2_000_000), (), "too-large"),
])
def test_classify(e, ex, reason):
    assert classify(e, ex) == reason


def test_minified():
    assert is_minified("a.min.js", b"x")
    assert is_minified("a.js", b"var a=1;" * 400)
    assert not is_minified("a.js", b"function a() {\n  return 1;\n}\n" * 100)
