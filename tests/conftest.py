"""Test helpers: build local bare repos with arbitrary (even hostile) content.

Trees are written with git plumbing (hash-object + mktree + commit-tree) instead of a
checkout, so names that Windows cannot store ("a:b.py", "aux.py", non-UTF-8 bytes) can be
put into a repo exactly as a Linux author could have committed them.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

ENV = {**os.environ, "GIT_AUTHOR_NAME": "Dead Dev", "GIT_AUTHOR_EMAIL": "dead@example.com",
       "GIT_COMMITTER_NAME": "Dead Dev", "GIT_COMMITTER_EMAIL": "dead@example.com",
       "GIT_AUTHOR_DATE": "1262304000 +0000", "GIT_COMMITTER_DATE": "1262304000 +0000"}


def _git(repo: Path, *args: str, data: bytes | None = None) -> bytes:
    return subprocess.run(["git", "-C", str(repo), *args], input=data, capture_output=True,
                          check=True, env=ENV).stdout


def _blob(repo: Path, data: bytes) -> str:
    return _git(repo, "hash-object", "-w", "--stdin", data=data).decode().strip()


def _tree(repo: Path, node: dict) -> str:
    lines = []
    for name, value in sorted(node.items()):
        if isinstance(value, dict):
            lines.append(b"040000 tree " + _tree(repo, value).encode() + b"\t" + name)
        elif isinstance(value, tuple) and value[0] == "symlink":
            lines.append(b"120000 blob " + _blob(repo, value[1].encode()).encode() + b"\t" + name)
        elif isinstance(value, tuple) and value[0] == "submodule":
            lines.append(b"160000 commit " + value[1].encode() + b"\t" + name)
        else:
            lines.append(b"100644 blob " + _blob(repo, value).encode() + b"\t" + name)
    return _git(repo, "mktree", "-z", "--missing", data=b"\0".join(lines) + b"\0").decode().strip()


def make_repo(root: Path, files: dict, name: str = "organ") -> tuple[str, str]:
    """``files`` maps a path (str or bytes) to bytes content, or to ("symlink", target) or
    ("submodule", sha). Returns (file:// URL, commit sha)."""
    repo = root / f"{name}.git"
    subprocess.run(["git", "init", "--bare", "--quiet", str(repo)], check=True)
    tree: dict = {}
    for path, content in files.items():
        parts = (path if isinstance(path, bytes) else path.encode("utf-8")).split(b"/")
        node = tree
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = content
    tree_sha = _tree(repo, tree)
    sha = _git(repo, "commit-tree", tree_sha, "-m", "dead project").decode().strip()
    _git(repo, "update-ref", "refs/heads/main", sha)
    _git(repo, "symbolic-ref", "HEAD", "refs/heads/main")
    return repo.as_uri(), sha


@pytest.fixture
def repo_factory(tmp_path):
    counter = {"n": 0}

    def factory(files: dict) -> tuple[str, str]:
        counter["n"] += 1
        return make_repo(tmp_path / "remotes", files, name=f"organ{counter['n']}")

    (tmp_path / "remotes").mkdir()
    return factory


@pytest.fixture(scope="session", autouse=True)
def _no_loss_check_unless_asked():
    """The Judge's loss check calls a model in every critic round. Tests built before it script only the Judge and
    the critic, so it reads nothing for them; the tests of the loss check put the real one back."""
    from kodoku import judge
    with pytest.MonkeyPatch.context() as m:
        m.setattr(judge, "check_losses", lambda plan, dossiers, model, budget, store: (
            [], {"read": 0, "misfits": 0, "unread": 0, "detail": []}))
        yield
