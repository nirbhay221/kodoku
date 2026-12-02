"""First-party submodules are read as part of the organ; third-party ones stay out; hostile URLs are refused."""

from __future__ import annotations

import pytest
from conftest import make_repo

from kodoku.cite import CitationChecker
from kodoku.drain import drain_organ
from kodoku.gitrepo import Git, MultiReader, first_party_url, include_parts
from kodoku.jar import Organ

O = "https://github.com/ushahidi/SwiftRiver"


@pytest.mark.parametrize("sub, want", [
    ("git://github.com/ushahidi/swiftriver-plugin-rss.git", "https://github.com/ushahidi/swiftriver-plugin-rss.git"),
    ("git@github.com:ushahidi/swiftcore.git", "https://github.com/ushahidi/swiftcore.git"),
    ("../swiftcore.git", "https://github.com/ushahidi/swiftcore.git"),
    ("https://GitHub.com/Ushahidi/x", "https://GitHub.com/Ushahidi/x"),
    ("git://github.com/kohana/core.git", None),            # another owner: a library
    ("https://gitlab.com/ushahidi/x.git", None),            # another host
    ("https://github.com/ushahidi/../evil/x.git", None),    # leaves the owner after the check
    ("https://github.com/ushahidi/%2e%2e/evil/x", None),
    ("https://token@github.com/ushahidi/x", None),
    ("https://github.com/ushahidi/x?ref=evil", None),
    ("https://github.com:8443/ushahidi/x", None),
    ("http://github.com/ushahidi/x", None),
    ("file:///etc/passwd", None),
    ("https://github.com/ushahidi", None),                  # no repo
    ("ext::sh -c touch% /tmp/pwned", None),
])
def test_only_the_organs_own_owner_counts_as_first_party(sub, want):
    assert first_party_url(O, sub) == want


@pytest.fixture
def git(tmp_path):
    return Git(tmp_path / "cache", allow_file=True, timeout=120)


def organ_with_parts(tmp_path):
    remotes, elsewhere = tmp_path / "remotes", tmp_path / "elsewhere"
    remotes.mkdir()
    elsewhere.mkdir()
    _, part_sha = make_repo(remotes, {"core.py": b"def fetch_feed(url):\n    return url\n", "LICENSE": b"x"},
                            name="swiftcore")
    lib_url, lib_sha = make_repo(elsewhere, {"fw.py": b"def framework():\n    pass\n"}, name="framework")
    gitmodules = (b'[submodule "plugins/core"]\n\tpath = plugins/core\n\turl = ../swiftcore.git\n'
                  b'[submodule "system"]\n\tpath = system\n\turl = ' + lib_url.encode() + b"\n")
    url, sha = make_repo(remotes, {
        ".gitmodules": gitmodules, "LICENSE": b"MIT License\n\nPermission is hereby granted, free of charge",
        "app.py": b"def main():\n    pass\n",
        "plugins/core": ("submodule", part_sha), "system": ("submodule", lib_sha),
        "lost": ("submodule", "2" * 40),  # not in .gitmodules: unknown, so it is reported
    }, name="river")
    return url, sha, part_sha


def test_a_first_party_part_is_read_and_cited_like_the_organs_own_files(tmp_path, git):
    url, sha, part_sha = organ_with_parts(tmp_path)
    repo, _ = git.fetch(url, sha)
    entries, parts, vendored, missing = include_parts(git, url, repo, sha, git.ls_tree(repo, sha))
    assert [p["path"] for p in parts] == ["plugins/core"] and parts[0]["commit"] == part_sha
    assert [v["path"] for v in vendored] == ["system"] and missing == ["lost"]
    paths = {e.path for e in entries}
    assert {"plugins/core/core.py", "app.py"} <= paths and "plugins/core" not in paths
    with MultiReader(git, repo, entries) as r:
        check = CitationChecker(entries, r)
        assert check.check("plugins/core/core.py", [1, 2]).ok
        assert not check.check("plugins/core/core.py", [1, 3]).ok  # past the end of the part's file
        assert check.check("app.py", [1, 2]).ok


def test_drain_takes_the_part_in_and_reports_only_what_is_really_missing(tmp_path, git):
    url, sha, part_sha = organ_with_parts(tmp_path)
    d, files = drain_organ(Organ("river", url, None, "MIT", ()), git, scanner=None)
    inv = d["inventory"]
    assert inv["parts"] == [{"path": "plugins/core", "repo": (tmp_path / "remotes" / "swiftcore.git").as_uri(),
                             "commit": part_sha, "files": 2}]
    assert [v["path"] for v in inv["vendored_submodules"]] == ["system"]
    assert inv["submodules"] == ["lost"]  # the library is not counted as missing code
    assert "plugins/core/core.py" in {f["path"] for f in files}
    assert d["license"]["files"] == ["LICENSE"]  # a part's license is not the organ's
    assert any("1 git submodules could not be read" in r and "lost" in r for r in d["status_reasons"])
    assert "cache" not in str(inv["parts"])  # no local path reaches the dossier


def test_a_part_the_jar_excludes_is_not_fetched_and_not_missing(tmp_path, git):
    url, sha, _ = organ_with_parts(tmp_path)
    d, files = drain_organ(Organ("river", url, None, "MIT", ("plugins/core/",)), git, scanner=None)
    inv = d["inventory"]
    assert inv["parts"] == [] and "plugins/core" in [v["path"] for v in inv["vendored_submodules"]]
    assert inv["submodules"] == ["lost"] and not any(f["path"].startswith("plugins/") for f in files)
