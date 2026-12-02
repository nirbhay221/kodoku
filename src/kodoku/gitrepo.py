"""Safe git access for dead repos.

Organs are fetched into bare repositories and never checked out. Everything is read from
git objects, so symlinks cannot point outside the repo, Windows-illegal file names cannot
break a checkout, and line endings are exactly what the authors committed.
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .jar import normalize_repo
from .proc import run_limited

SHA1_RE = re.compile(r"^[0-9a-f]{40}$")


class GitError(RuntimeError):
    pass


@dataclass(frozen=True)
class TreeEntry:
    path: str  # decoded path, or a backslash-escaped form when not valid UTF-8
    path_ok: bool  # False when the raw path was not valid UTF-8
    mode: str
    kind: str  # "blob" or "commit" (submodule)
    oid: str
    size: int | None  # None for submodules
    repo: str | None = None  # the cached repo holding the blob, for files of an included part; None = the organ's

    @property
    def is_symlink(self) -> bool:
        return self.mode == "120000"

    @property
    def is_submodule(self) -> bool:
        return self.kind == "commit"


class Git:
    def __init__(self, cache_dir: Path, allow_file: bool = False, timeout: int = 900):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.timeout = timeout
        self.allow_file = allow_file
        empty = self.cache_dir / "empty.gitconfig"
        if not empty.exists():
            empty.write_text("", encoding="utf-8")
        home = self.cache_dir / "no-home"  # no ~/.netrc and no ~/.config/git
        home.mkdir(exist_ok=True)
        # Editors export GIT_ASKPASS, which answers with the user's saved login or opens a prompt even when
        # credential helpers and terminal prompts are off. No inherited git setting is passed on.
        inherited = {k: v for k, v in os.environ.items()
                     if not k.upper().startswith(("GIT_", "VSCODE_GIT_")) and k.upper() != "SSH_ASKPASS"}
        self.env = {
            **inherited,
            "HOME": str(home.resolve()),
            "XDG_CONFIG_HOME": str(home.resolve()),
            "GIT_TERMINAL_PROMPT": "0",  # never hang on a password prompt for a missing repo
            "GCM_INTERACTIVE": "never",
            "GIT_CONFIG_GLOBAL": str(empty),  # ignore the user's url rewrites, helpers, hooks
            "GIT_CONFIG_COUNT": "0",
            "LC_ALL": "C",
        }
        self.base = [
            "git",
            "-c", "protocol.allow=never",
            "-c", "protocol.https.allow=always",
            "-c", f"protocol.file.allow={'always' if allow_file else 'never'}",
            "-c", "credential.helper=",
            "-c", "core.askPass=",
            "-c", "core.fsmonitor=false",
            "-c", "core.hooksPath=" + str(self.cache_dir / "no-hooks"),
            "-c", "submodule.recurse=false",
            "-c", "fetch.recurseSubmodules=false",
            "-c", "core.quotepath=false",
            "-c", "gc.auto=0",
        ]

    def run(self, args: list[str], cwd: Path | None = None, timeout: int | None = None) -> bytes:
        cmd = self.base + (["-C", str(cwd)] if cwd else []) + args
        try:
            p = run_limited(cmd, timeout or self.timeout, env=self.env)
        except subprocess.TimeoutExpired as e:
            raise GitError(f"git {args[0]} timed out after {e.timeout}s") from e
        if p.returncode != 0:
            err = p.stderr.decode("utf-8", "replace").strip().splitlines()
            raise GitError(f"git {args[0]} failed: {err[-1] if err else 'exit ' + str(p.returncode)}")
        return p.stdout

    def repo_dir(self, url: str) -> Path:
        return self.cache_dir / "repos" / hashlib.sha256(normalize_repo(url).encode()).hexdigest()[:16]

    def remote_head(self, url: str) -> str:
        out = self.run(["ls-remote", url, "HEAD"], timeout=120).decode("ascii", "replace")
        for line in out.splitlines():
            sha, _, ref = line.partition("\t")
            if ref == "HEAD":
                if not SHA1_RE.match(sha):
                    raise GitError(f"remote HEAD {sha!r} is not a SHA-1 commit id")
                return sha
        raise GitError("remote has no HEAD (empty repository or no default branch)")

    def has_commit(self, repo: Path, sha: str) -> bool:
        try:
            return self.run(["cat-file", "-t", sha], cwd=repo).strip() == b"commit"
        except GitError:
            return False

    def fetch(self, url: str, commit: str | None) -> tuple[Path, str]:
        """Fetch one commit of ``url`` into a cached bare repo. Returns (repo dir, commit sha)."""
        repo = self.repo_dir(url)
        if not (repo / "HEAD").exists():
            repo.mkdir(parents=True, exist_ok=True)
            self.run(["init", "--bare", "--quiet", str(repo)])
        sha = commit or self.remote_head(url)
        if self.has_commit(repo, sha):
            return repo, sha
        try:
            self.run(["fetch", "--quiet", "--no-tags", "--depth", "1", url, sha], cwd=repo)
        except GitError:
            # Some servers refuse fetching a commit by id; fall back to all branches.
            self.run(["fetch", "--quiet", "--no-tags", url, "+refs/heads/*:refs/kodoku/heads/*"], cwd=repo)
        if not self.has_commit(repo, sha):
            raise GitError(f"commit {sha} not found in {url}")
        # Keep the commit reachable so it is never garbage-collected from the cache.
        self.run(["update-ref", f"refs/kodoku/pinned/{sha}", sha], cwd=repo)
        return repo, sha

    def deepen(self, url: str, repo: Path) -> None:
        """Fetch the full history behind a shallow cached repo (only for `drain --history`)."""
        if self.run(["rev-parse", "--is-shallow-repository"], cwd=repo).strip() == b"true":
            self.run(["fetch", "--quiet", "--no-tags", "--unshallow", url, "+refs/heads/*:refs/kodoku/heads/*"],
                     cwd=repo)

    def ls_tree(self, repo: Path, sha: str) -> list[TreeEntry]:
        out = self.run(["ls-tree", "-r", "-z", "--full-tree", "--long", sha], cwd=repo)
        entries = []
        for rec in out.split(b"\0"):
            if not rec:
                continue
            meta, _, raw_path = rec.partition(b"\t")
            mode, kind, oid, size = meta.decode("ascii").split()
            try:
                path, ok = raw_path.decode("utf-8"), True
            except UnicodeDecodeError:
                path, ok = raw_path.decode("utf-8", "backslashreplace"), False
            if kind not in ("blob", "commit"):
                continue
            entries.append(TreeEntry(path, ok, mode, kind, oid, None if size == "-" else int(size)))
        entries.sort(key=lambda e: e.path)
        return entries


class BlobReader:
    """Reads many blobs through one ``git cat-file --batch`` process."""

    def __init__(self, git: Git, repo: Path):
        self.proc = subprocess.Popen(
            git.base + ["-C", str(repo), "cat-file", "--batch"],
            env=git.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )

    def read(self, oid: str) -> bytes:
        assert self.proc.stdin and self.proc.stdout
        self.proc.stdin.write(oid.encode("ascii") + b"\n")
        self.proc.stdin.flush()
        header = self.proc.stdout.readline().split()
        if len(header) != 3 or header[1] != b"blob":
            raise GitError(f"object {oid} is not a readable blob")
        size = int(header[2])
        data = self.proc.stdout.read(size)
        self.proc.stdout.read(1)  # trailing newline after each object
        if len(data) != size:
            raise GitError(f"short read for {oid}")
        return data

    def close(self) -> None:
        if self.proc.stdin:
            self.proc.stdin.close()
        try:
            self.proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.proc.kill()

    def __enter__(self) -> "BlobReader":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


class MultiReader:
    """Reads blobs of the organ and of its included parts, each from the repo that holds it."""

    def __init__(self, git: Git, repo: Path, entries: list[TreeEntry]):
        self.owner = {e.oid: e.repo for e in entries if e.repo}
        self.readers = {None: BlobReader(git, repo)}
        try:
            for r in sorted({r for r in self.owner.values() if r}):
                self.readers[r] = BlobReader(git, Path(r))
        except Exception:
            self.close()
            raise

    def read(self, oid: str) -> bytes:
        return self.readers[self.owner.get(oid)].read(oid)

    def close(self) -> None:
        for r in self.readers.values():
            r.close()

    def __enter__(self) -> "MultiReader":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


# --- parts: first-party submodules -----------------------------------------------------------
# Old projects often keep their own code in submodules (SwiftRiver's stream plugins live in separate repos).
# A submodule from the same owner as the organ is part of it: fetched at the commit the organ pins and read
# like the organ's own files. Anything else is a third-party library and stays out, as vendored code does.

MAX_PARTS = 30
_SCP = re.compile(r"^[\w.-]+@([\w.-]+):(.+)$")  # git@github.com:owner/repo.git


def submodule_urls(git: Git, repo: Path, sha: str) -> dict[str, str]:
    """path -> url from the organ's .gitmodules at its pinned commit (read as data, never run)."""
    try:
        out = git.run(["config", "--blob", f"{sha}:.gitmodules", "--get-regexp", r"^submodule\..*\.(path|url)$"],
                      cwd=repo)
    except GitError:
        return {}
    paths, urls = {}, {}
    for line in out.decode("utf-8", "replace").splitlines():
        key, _, val = line.partition(" ")
        name, _, kind = key[len("submodule."):].rpartition(".")
        (paths if kind == "path" else urls)[name] = val.strip()
    return {p: urls[n] for n, p in paths.items() if n in urls}


def first_party_url(organ_url: str, sub_url: str, allow_file: bool = False) -> str | None:
    """The https (or, in tests, file) URL of a submodule from the organ's own owner; None for anything else."""
    from urllib.parse import urljoin, urlsplit
    u = sub_url.strip()
    if u.startswith(("./", "../")):
        u = urljoin(organ_url.rstrip("/") + "/", u)
    m = _SCP.match(u)
    if m:
        u = f"https://{m.group(1)}/{m.group(2)}"
    if u.startswith("git://"):
        u = "https://" + u[len("git://"):]
    o, s = urlsplit(organ_url), urlsplit(u)
    # the URL comes from the organ, which is untrusted: ../ or an escape could leave the owner after the check
    if (s.query or s.fragment or s.username or s.password or s.port or "%" in s.path or "\\" in s.path
            or any(seg in (".", "..") for seg in s.path.split("/"))):
        return None
    if s.scheme == "file" or o.scheme == "file":
        if not (allow_file and s.scheme == o.scheme == "file"):
            return None
        same = Path(s.path).parent.as_posix().lower() == Path(o.path.rstrip("/")).parent.as_posix().lower()
        return u if same else None
    if s.scheme != "https" or o.scheme != "https" or (s.hostname or "").lower() != (o.hostname or "").lower():
        return None
    owner = lambda p: p.strip("/").split("/")[0].lower()  # noqa: E731
    if not s.path.strip("/") or "/" not in s.path.strip("/") or owner(s.path) != owner(o.path):
        return None
    return u


def include_parts(git: Git, organ_url: str, repo: Path, sha: str, entries: list[TreeEntry],
                  skip=lambda path: False) -> tuple[list[TreeEntry], list[dict], list[dict], list[str]]:
    """Replace first-party submodule entries with their files. Returns (entries, parts included,
    third-party submodules left out, first-party or unknown submodules that could not be read)."""
    urls = submodule_urls(git, repo, sha)
    out, parts, vendored, missing = [], [], [], []
    for e in entries:
        if not e.is_submodule:
            out.append(e)
            continue
        url = urls.get(e.path)
        fp = first_party_url(organ_url, url, git.allow_file) if url else None
        if url and (fp is None or skip(e.path + "/")):  # a library, or a part the jar excludes
            vendored.append({"path": e.path, "repo": url})
            out.append(e)
            continue
        if fp is None or len(parts) >= MAX_PARTS:
            missing.append(e.path)
            out.append(e)
            continue
        try:
            sub_repo, sub_sha = git.fetch(fp, e.oid)
            sub = git.ls_tree(sub_repo, sub_sha)
        except GitError:
            missing.append(e.path)
            out.append(e)
            continue
        files = 0
        for s in sub:
            # a submodule inside a part stays a submodule: it is listed, not followed
            out.append(TreeEntry(f"{e.path}/{s.path}", e.path_ok and s.path_ok, s.mode, s.kind, s.oid, s.size,
                                 None if s.is_submodule else str(sub_repo)))
            files += not s.is_submodule
        parts.append({"path": e.path, "repo": fp, "commit": sub_sha, "files": files, "cache": str(sub_repo)})
    out.sort(key=lambda x: x.path)
    return out, parts, vendored, missing
