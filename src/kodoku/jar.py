"""Load and validate a jar file: the list of dead repos a human puts in."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from urllib.parse import urlsplit

import jsonschema
import yaml


class JarError(ValueError):
    """The jar file is invalid. The message lists every problem found."""

    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("invalid jar:\n  - " + "\n  - ".join(problems))


@dataclass(frozen=True)
class Organ:
    id: str
    repo: str
    commit: str | None = None
    license: str | None = None
    exclude: tuple[str, ...] = field(default_factory=tuple)
    bundled: tuple[str, ...] = field(default_factory=tuple)  # folders of other projects' code; not looked at twice
    look_first: tuple[str, ...] = field(default_factory=tuple)  # where the behavior the organ exists for is
    role: str | None = None  # what the project did, in the words of the person who filled the jar


@dataclass(frozen=True)
class Jar:
    field: str
    organs: tuple[Organ, ...]


class _UniqueKeyLoader(yaml.SafeLoader):
    """SafeLoader that rejects duplicate mapping keys instead of silently keeping the last one."""


def _construct_mapping(loader: _UniqueKeyLoader, node: yaml.MappingNode, deep: bool = False):
    seen: dict = {}
    for key_node, _ in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in seen:
            raise yaml.constructor.ConstructorError(
                None, None, f"duplicate key {key!r}", key_node.start_mark
            )
        seen[key] = True
    return loader.construct_mapping(node, deep=deep)


_UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping
)

MAX_JAR_BYTES = 256 * 1024


def _schema() -> dict:
    text = resources.files("kodoku").joinpath("schemas/jar.schema.json").read_text("utf-8")
    return json.loads(text)


def repo_problem(url: str, allow_file: bool = False) -> str | None:
    """Return why a repo URL is not acceptable, or None when it is fine.

    Only plain https URLs are accepted: no credentials, query, fragment, port tricks or
    other schemes. ``allow_file`` exists for tests that use local repositories.
    """
    if any(c.isspace() for c in url) or "\x00" in url:
        return "contains whitespace or NUL"
    parts = urlsplit(url)
    if allow_file and parts.scheme == "file":
        return None
    if parts.scheme != "https":
        return "must use https://"
    if parts.username or parts.password or "@" in parts.netloc:
        return "must not contain credentials"
    if parts.query or parts.fragment:
        return "must not contain a query or fragment"
    host = parts.hostname or ""
    if not host or "." not in host:
        return "must have a real host name"
    path = parts.path.strip("/")
    if not path or ".." in path.split("/"):
        return "must have a repository path without '..'"
    return None


def normalize_repo(url: str) -> str:
    """Canonical form used to detect the same repo listed twice."""
    parts = urlsplit(url)
    path = parts.path.rstrip("/")
    if path.endswith(".git"):
        path = path[:-4]
    return f"{parts.scheme}://{(parts.hostname or '').lower()}{path.lower()}"


def load_jar(path: str | Path, allow_file: bool = False) -> Jar:
    p = Path(path)
    try:
        raw = p.read_bytes()
    except OSError as e:
        raise JarError([f"cannot read {p}: {e.strerror or e}"]) from e
    if len(raw) > MAX_JAR_BYTES:
        raise JarError([f"jar file is larger than {MAX_JAR_BYTES} bytes"])
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise JarError([f"jar file is not UTF-8: {e}"]) from e
    try:
        # Aliases can expand a small file into a huge structure ("billion laughs"); a jar never needs them.
        for event in yaml.parse(text, Loader=yaml.SafeLoader):
            if isinstance(event, yaml.AliasEvent):
                raise JarError(["YAML aliases (*name) are not allowed in a jar"])
        data = yaml.load(text, Loader=_UniqueKeyLoader)  # noqa: S506 - SafeLoader subclass
    except yaml.YAMLError as e:
        raise JarError([f"YAML error: {e}"]) from e
    if data is None:
        raise JarError(["jar file is empty"])
    return parse_jar(data, allow_file=allow_file)


def parse_jar(data: object, allow_file: bool = False) -> Jar:
    validator = jsonschema.Draft202012Validator(_schema())
    problems = []
    for err in sorted(validator.iter_errors(data), key=lambda e: list(map(str, e.absolute_path))):
        where = "/".join(str(x) for x in err.absolute_path) or "(top level)"
        msg = err.message
        if err.validator == "type" and err.instance is not None and not isinstance(err.instance, str):
            msg += " (quote the value in YAML so it stays text)"
        problems.append(f"{where}: {msg}")
    if problems:
        raise JarError(problems)

    assert isinstance(data, dict)
    seen_ids: dict[str, int] = {}
    seen_repos: dict[str, int] = {}
    organs = []
    for i, o in enumerate(data["organs"]):
        where = f"organs/{i}"
        if o["id"] in seen_ids:
            problems.append(f"{where}/id: duplicate id {o['id']!r} (also organs/{seen_ids[o['id']]})")
        seen_ids.setdefault(o["id"], i)
        why = repo_problem(o["repo"], allow_file=allow_file)
        if why:
            problems.append(f"{where}/repo: {why}")
        else:
            norm = normalize_repo(o["repo"])
            if norm in seen_repos:
                problems.append(f"{where}/repo: same repository as organs/{seen_repos[norm]}")
            seen_repos.setdefault(norm, i)
        excludes = tuple(o.get("exclude", ()))
        for pat in excludes:
            if pat.startswith("/") or "\\" in pat or ".." in pat.split("/"):
                problems.append(f"{where}/exclude: {pat!r} must be a relative path pattern using '/'")
        bundled = o.get("bundled", ())
        for b in bundled:
            if b.startswith("/") or "\\" in b or ".." in b.split("/") or not b.endswith("/"):
                problems.append(f"{where}/bundled: {b!r} must be a relative folder ending in '/'")
        organs.append(Organ(o["id"], o["repo"], o.get("commit"), o.get("license"), excludes, tuple(bundled), tuple(o.get("look_first", ())), o.get("role")))
    if problems:
        raise JarError(problems)
    return Jar(data["field"], tuple(organs))
