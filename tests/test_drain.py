import json
import shutil

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from kodoku import deps
from kodoku.cite import CitationChecker
from kodoku.drain import drain_organ, run_drain
from kodoku.gitrepo import BlobReader, Git, GitError
from kodoku.jar import Organ

MIT = (b"Permission is hereby granted, free of charge, to any person ... The above copyright notice "
       b"and this permission notice shall be included")

HOSTILE = {
    "LICENSE": MIT,
    "vendor/lib/LICENSE": b"GNU GENERAL PUBLIC LICENSE Version 3",
    "app/report.py": b"class Report:\r\n    def save(self):\r\n        return 1\r\n",
    "app/old.py": b'print "python 2"\ndef legacy():\n    pass\n',
    "app/broken.py": b"def broken(:\n",
    "app/cafe.php": b"<?php\n// caf\xe9\nfunction caf() {}\n",
    "web/app.min.js": b"var a=1;",
    "web/bundle.js": b"var a=1;" * 400,
    "node_modules/x/index.js": b"function vendored(){}",
    "node_modules/x/package.json": b'{"dependencies": {"lodash": "1.0.0"}}',
    "system/core.php": b"<?php function framework() {}",
    "img/logo.png": b"\x89PNG\r\n\x1a\n\0\0\0",
    "fake.py": b"\0\0binary pretending to be python",
    "aux.py": b"def windows_reserved_name():\n    pass\n",
    "a:b.py": b"def colon_in_name():\n    pass\n",
    "dir with space/ü.py": b"def unicode_path():\n    pass\n",
    b"latin1-\xe9.py": b"def bad_path():\n    pass\n",
    "escape": ("symlink", "../../../../etc/passwd"),
    "lib/sub": ("submodule", "1" * 40),
    "requirements.txt": b"django==1.2\n",
}


@pytest.fixture
def git(tmp_path):
    return Git(tmp_path / "cache", allow_file=True, timeout=120)


def test_hostile_repo_is_drained_safely(repo_factory, git):
    url, sha = repo_factory(HOSTILE)
    organ = Organ("hostile", url, None, "MIT", ("system/",))
    d, files = drain_organ(organ, git, scanner=None)

    assert d["status"] == "incomplete" and d["commit"] == sha
    assert d["stages_done"] == ["fetch", "license", "inventory", "index", "facts"]  # deps did not run: no scanner
    assert d["license"]["detected"] == ["MIT"] and d["license"]["matches_declared"] is True
    assert d["license"]["other_license_files"] == ["vendor/lib/LICENSE"]

    reasons = {x["file"]: x["reason"] for x in d["not_analyzed"]}
    assert reasons["web/app.min.js"] == "minified"
    assert reasons["web/bundle.js"] == "minified"
    assert reasons["node_modules/x/index.js"] == "vendored"
    assert reasons["system/core.php"] == "excluded-by-jar"
    assert reasons["img/logo.png"] == "unsupported-language"
    assert reasons["fake.py"] == "binary"
    assert reasons["latin1-\\xe9.py"] == "undecodable-path"

    indexed = {f["path"]: f for f in files}
    assert {"aux.py", "a:b.py", "dir with space/ü.py", "app/report.py", "app/old.py", "app/cafe.php"} <= set(indexed)
    assert indexed["app/broken.py"]["parse_errors"] is True
    assert {"kind": "function", "name": "save", "start_line": 2, "end_line": 3} in indexed["app/report.py"]["definitions"]

    inv = d["inventory"]
    assert inv["symlinks"] == ["escape"] and inv["submodules"] == ["lib/sub"]
    assert any("1 git submodules could not be read" in r and "lib/sub" in r for r in d["status_reasons"])
    assert inv["files_total"] == len(HOSTILE) - 1  # submodule is not a file
    assert d["dependencies"]["outcome"] == "scanner-missing"
    assert d["dependencies"]["manifests"] == ["requirements.txt"]  # vendored package.json excluded
    assert any("dependency scan failed" in r for r in d["status_reasons"])


def test_drain_is_deterministic(repo_factory, tmp_path):
    url, _ = repo_factory(HOSTILE)
    organ = Organ("hostile", url)
    a = drain_organ(organ, Git(tmp_path / "c1", allow_file=True), None)
    b = drain_organ(organ, Git(tmp_path / "c2", allow_file=True), None)
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def test_unreachable_and_wrong_commit(repo_factory, git, tmp_path):
    missing = (tmp_path / "nope.git").as_uri()
    d, _ = drain_organ(Organ("gone", missing), git, None)
    assert d["status"] == "unreachable" and d["commit"] is None and d["stages_done"] == []

    url, _ = repo_factory({"a.py": b"x = 1\n"})
    d, _ = drain_organ(Organ("wrong", url, "f" * 40), git, None)
    assert d["status"] == "unreachable" and "not found" in d["status_reasons"][0]


def test_pinned_commit_and_cache_reuse(repo_factory, git):
    url, sha = repo_factory({"a.py": b"x = 1\n"})
    repo1, s1 = git.fetch(url, sha)
    repo2, s2 = git.fetch(url, None)
    assert repo1 == repo2 and s1 == s2 == sha


def test_file_urls_refused_unless_allowed(repo_factory, tmp_path):
    url, _ = repo_factory({"a.py": b"x = 1\n"})
    with pytest.raises(GitError):
        Git(tmp_path / "strict").fetch(url, None)


def test_empty_repo_is_unreachable(tmp_path, git):
    import subprocess
    bare = tmp_path / "empty.git"
    subprocess.run(["git", "init", "--bare", "--quiet", str(bare)], check=True)
    d, _ = drain_organ(Organ("empty", bare.as_uri()), git, None)
    assert d["status"] == "unreachable" and "no HEAD" in d["status_reasons"][0]


def test_no_license_and_no_code(repo_factory, git):
    url, _ = repo_factory({"README": b"hello"})
    d, _ = drain_organ(Organ("bare", url, None, "MIT"), git, None)
    assert "no license file at the repository root" in d["status_reasons"]
    assert "no source files in a supported language were indexed" in d["status_reasons"]
    assert d["license"]["matches_declared"] is None


def test_license_mismatch_is_flagged(repo_factory, git):
    url, _ = repo_factory({"LICENSE": MIT, "a.py": b"x=1\n"})
    d, _ = drain_organ(Organ("m", url, None, "GPL-3.0"), git, None)
    assert d["license"]["matches_declared"] is False
    assert any("does not match" in r for r in d["status_reasons"])


def test_run_drain_writes_valid_outputs(repo_factory, tmp_path):
    url1, _ = repo_factory({"LICENSE": MIT, "a.py": b"def f():\n    pass\n"})
    jar = tmp_path / "jar.yaml"
    jar.write_text(
        f"field: test\norgans:\n  - id: one\n    repo: {url1}\n  - id: two\n    repo: {(tmp_path / 'x.git').as_uri()}\n",
        encoding="utf-8",
    )
    out = run_drain(jar, tmp_path / "runs", tmp_path / "cache", allow_file=True, scanner="definitely-missing")
    run = json.loads((out / "run.json").read_text(encoding="utf-8"))
    assert [o["status"] for o in run["organs"]] == ["incomplete", "unreachable"]
    for organ in ("one", "two"):
        assert (out / organ / "dossier.json").exists() and (out / organ / "dossier.md").exists()
    out2 = run_drain(jar, tmp_path / "runs", tmp_path / "cache", allow_file=True, scanner="definitely-missing")
    assert out2 != out  # a second run never overwrites the first


# --- citations -------------------------------------------------------------

line = st.binary(max_size=20).map(lambda b: b.replace(b"\n", b"").replace(b"\r", b""))
content = st.tuples(st.lists(line, max_size=12), st.sampled_from([b"\n", b"\r\n"]), st.booleans()).map(
    lambda t: t[1].join(t[0]) + (t[1] if t[2] and t[0] else b"")
)


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(data=content, start=st.integers(-2, 15), length=st.integers(-2, 15))
def test_citation_accepts_exactly_the_real_lines(tmp_path_factory, data, start, length):
    from conftest import make_repo
    root = tmp_path_factory.mktemp("cite")
    url, sha = make_repo(root, {"f.py": data, "link": ("symlink", "f.py")})
    git = Git(root / "cache", allow_file=True)
    repo, _ = git.fetch(url, sha)
    entries = git.ls_tree(repo, sha)
    lines = len(data.split(b"\n")) - (1 if data.endswith(b"\n") else 0) if data else 0
    end = start + length
    with BlobReader(git, repo) as reader:
        checker = CitationChecker(entries, reader)
        assert checker.check("f.py", [start, end]).ok == (1 <= start <= end <= lines)
        assert not checker.check("link", [1, 1]).ok
        assert not checker.check("missing.py", [1, 1]).ok
        assert not checker.check("../f.py", [1, 1]).ok
        assert not checker.check("f.py", [True, 1]).ok
        assert not checker.check("f.py", "1-2").ok


# --- dependency scan -------------------------------------------------------

def test_osv_output_parsing_maps_paths_back(tmp_path):
    data = {"results": [{"source": {"path": str(tmp_path / "0" / "requirements.txt"), "type": "lockfile"},
                         "packages": [
                             {"package": {"name": "django", "version": "1.2", "ecosystem": "PyPI"},
                              "groups": [{"ids": ["PYSEC-1", "GHSA-1"], "max_severity": "6.1"}],
                              "vulnerabilities": [{"id": "PYSEC-1", "aliases": ["GHSA-1"], "summary": "bad"}]},
                             {"package": {"name": "requests", "version": "", "ecosystem": "PyPI"}}]}]}
    pkgs = deps.parse_output(data, tmp_path, {"0/requirements.txt": "server/requirements.txt"})
    assert pkgs[0]["source"] == "server/requirements.txt"
    assert pkgs[0]["vulns"] == [{"id": "PYSEC-1", "aliases": ["GHSA-1"], "summary": "bad", "max_severity": "6.1"}]
    assert pkgs[1]["vulns"] == []


def test_scan_with_no_manifests_or_no_scanner():
    assert deps.scan({}, "osv")["outcome"] == "no-manifests"
    assert deps.scan({"requirements.txt": b"a==1"}, None)["outcome"] == "scanner-missing"


def test_case_colliding_and_unstorable_manifest_names(tmp_path, monkeypatch):
    seen = {}

    class P:
        returncode = 128
        stdout = b""
        stderr = b""

    def fake_run(cmd, **kw):
        from pathlib import Path
        root = Path(cmd[-1])
        seen["files"] = sorted(str(p.relative_to(root)).replace("\\", "/") for p in root.rglob("*") if p.is_file())
        return P()

    monkeypatch.setattr(deps.subprocess, "run", fake_run)
    monkeypatch.setattr(deps, "scanner_version", lambda s: "test")
    r = deps.scan({"requirements.txt": b"a==1", "Requirements.txt": b"b==1", "x/requirements:1.txt": b"c"}, "osv")
    assert seen["files"] == ["0/Requirements.txt", "1/requirements.txt"]
    assert "requirements:1.txt" in r["detail"] and r["outcome"] == "no-packages"


@pytest.mark.network
@pytest.mark.skipif(deps.find_scanner() is None, reason="osv-scanner not installed")
def test_real_osv_scan_finds_known_vulnerabilities():
    r = deps.scan({"server/requirements.txt": b"django==1.2\n"}, deps.find_scanner())
    assert r["outcome"] == "scanned", r
    django = [p for p in r["packages"] if p["name"] == "django"][0]
    assert django["source"] == "server/requirements.txt" and len(django["vulns"]) > 10
