"""The section draft: split, rebuild, replace one part, and refuse what is malformed."""

from __future__ import annotations

import ast

import pytest

from kodoku.agent import ToolFailure
from kodoku.srcdraft import SourceDraft, source_tools, split_module

MOD = '''"""Doc."""
import re

LIMIT = 3


# finds people
@decorator
def find(name):
    return name


class Store:
    def get(self):
        return 1


x = find("a")
y = 2


def find():  # same name again
    return 0
'''


def test_split_gives_one_section_per_definition_and_rebuilds_the_same_code():
    parts = split_module(MOD)
    assert [n for n, _ in parts] == ["header", "find", "store", "code", "find_2"]
    assert dict(parts)["find"].startswith("# finds people\n@decorator\ndef find")  # comment and decorator stay
    assert dict(parts)["header"].startswith('"""Doc."""')
    assert ast.dump(ast.parse(SourceDraft(MOD).source())) == ast.dump(ast.parse(MOD))


def test_code_that_does_not_parse_is_kept_whole():
    assert split_module("def broken(:\n    pass\n") == [("module", "def broken(:\n    pass")]
    assert split_module("") == [] and SourceDraft("").source() == ""


def test_replacing_one_section_changes_only_it():
    d = SourceDraft(MOD)
    tools = {t.name: t for t in source_tools(d)}
    assert tools["put_section"].handler({"name": "store", "code": "class Store:\n    pass"}).startswith("replaced store")
    src = d.source()
    assert "class Store:\n    pass" in src and "def get(self)" not in src and src.index("def find(name)") < src.index("class Store")
    assert "added extra" in tools["put_section"].handler({"name": "extra", "code": "z = 1"})
    assert d.source().rstrip().endswith("z = 1")  # new sections go last
    assert "removed 1; no section ['nope']" in tools["remove_sections"].handler({"names": ["extra", "nope"]})
    assert tools["view_source"].handler({"name": "store"}) == "class Store:\n    pass"
    assert "no section 'gone'" in tools["view_source"].handler({"name": "gone"})
    assert tools["view_source"].handler({}).startswith("sections in order: header (")
    with pytest.raises(ToolFailure):
        d.put("Bad Name", "x = 1")
