"""C#: Entity Framework models (named by DbSet, linked later) and ASP.NET MVC and Web API actions."""

from __future__ import annotations

import re

from .base import Source, join
from .scan import block_end, mask

_CLASS = re.compile(r"\b(?:class|record)\s+(\w+)(?:<[^>{]*>)?\s*(?::\s*([^{]+?))?\s*\{")
_PROPERTY = re.compile(r"\bpublic\s+(?:virtual\s+|override\s+|required\s+|new\s+)*([\w.]+(?:<[\w<>,. ?]+>)?(?:\[\])?\??)"
                       r"\s+(\w+)\s*\{\s*(?:get\b|set\b)")
_DBSET = re.compile(r"\b(?:DbSet|IDbSet)\s*<\s*([\w.]+)\s*>")
_ACTION = re.compile(r"\bpublic\s+(?:(?:virtual|override|async|new)\s+)*(?!static\b|class\b|readonly\b|const\b)"
                     r"([\w.<>\[\]?, ]+?)\s+(\w+)\s*\(")
VALUE_TYPES = set("int long short byte bool decimal double float DateTime DateTimeOffset Guid TimeSpan char".split())
CHECKS = {"Required", "StringLength", "MaxLength", "MinLength", "Range", "EmailAddress", "RegularExpression", "Phone",
          "Compare"}


def _attributes(src: Source, code: str, start: int) -> tuple[list[tuple[str, str]], int]:
    """The [Attribute(args)] list right above `start`, and where it begins."""
    out, i = [], start
    while True:
        j = i
        while j and code[j - 1].isspace():
            j -= 1
        if not j or code[j - 1] != "]":
            return out[::-1], i
        depth, k = 0, j - 1
        while k >= 0:
            depth += (code[k] == "]") - (code[k] == "[")
            if not depth:
                break
            k -= 1
        if k < 0:
            return out[::-1], i
        for m in re.finditer(r"(?:^|,)\s*(\w+)\s*(\([^)]*\))?", code[k + 1:j - 1]):
            args = src.text[k + 1 + m.start(2) + 1:k + 1 + m.end(2) - 1] if m.group(2) else ""
            out.append((m.group(1), args))
        i = k


def read(src: Source) -> None:
    code = mask(src.text, "csharp")

    def at(pos: int) -> int:
        return code.count("\n", 0, pos) + 1

    for m in _DBSET.finditer(code):
        src.found.classes.append({"source": "ef-dbset", "name": m.group(1).split(".")[-1], "fields": [],
                                  **src.cite(at(m.start(1)))})
    if re.search(r"(^|/)(Migrations)/", src.path):
        return  # generated from the models, which are read directly
    classes = [(m, block_end(code, m.end() - 1)) for m in _CLASS.finditer(code)]
    for m, end in classes:
        name, bases = m.group(1), [b.strip().split("<")[0] for b in (m.group(2) or "").split(",") if b.strip()]
        inner = [(a.start(), b) for a, b in classes if m.end() <= a.start() < end]
        own = lambda pos: not any(a <= pos <= b for a, b in inner)
        fields = []
        for p in _PROPERTY.finditer(code, m.end(), end):
            if not own(p.start()):
                continue
            attrs, _ = _attributes(src, code, p.start())
            kinds, type_ = dict(attrs), p.group(1)
            if "NotMapped" in kinds:
                continue
            key = "Key" in kinds or p.group(2).lower() in ("id", name.lower() + "id")
            needed = "Required" in kinds or key or type_ in VALUE_TYPES or "required" in p.group(0).split()
            size = re.match(r"\s*(\d+)", kinds.get("StringLength") or kinds.get("MaxLength") or "")
            generated = key and type_ in ("int", "long")
            fields.append(src.column(p.group(2), type_, at(p.start(2)), needed and not generated, not_null=needed,
                                     primary_key=True if key else None, generated=True if generated else None,
                                     max_length=int(size.group(1)) if size else None))
            for kind, args in attrs:
                if kind in CHECKS:
                    src.rule(name, p.group(2), kind, at(p.start(2)), args[:120] or None)
        src.found.classes.append({"source": "csharp-class", "name": name, "extends": bases[0] if bases else "",
                                  "fields": fields, **src.cite(at(m.start(1)))})
        if not name.endswith("Controller") or not bases:
            continue
        attrs, _ = _attributes(src, code, _declaration_start(code, m.start()))
        short = name[:-len("Controller")]
        api = any("ApiController" in b or b == "ControllerBase" for b in bases)
        prefix = next((re.search(r'"([^"]*)"', a).group(1) for k, a in attrs
                       if k in ("Route", "RoutePrefix") and re.search(r'"([^"]*)"', a)), None)
        for a in _ACTION.finditer(code, m.end(), end):
            if not own(a.start()) or code.count("{", m.end(), a.start()) != code.count("}", m.end(), a.start()):
                continue
            if a.group(1).split()[-1] in ("static", "class") or a.group(2) == "Dispose" or " static " in f" {a.group(1)} ":
                continue
            marks, _ = _attributes(src, code, a.start())
            kinds = dict(marks)
            if "NonAction" in kinds:
                continue
            verb = next((k[4:].upper() for k, _ in marks if re.match(r"Http(Get|Post|Put|Patch|Delete)$", k)), None)
            if verb is None and api:
                guess = re.match(r"(Get|Post|Put|Patch|Delete)", a.group(2))
                verb = guess.group(1).upper() if guess else None
            template = next((g.group(1) for k, v in marks
                             if (k == "Route" or k.startswith("Http")) and (g := re.search(r'"([^"]*)"', v))), None)
            if template is not None and template.startswith(("/", "~/")):
                path = join(template.lstrip("~"))
            elif prefix is not None or template is not None:
                path = join((prefix or "").replace("[controller]", short), template or "")
            elif api:
                path = join("api", short)
            else:
                path = join(short, "" if a.group(2) == "Index" else a.group(2))
            src.route(verb or "ANY", path.replace("[action]", a.group(2)), at(a.start(2)), f"{name}.{a.group(2)}")


def _declaration_start(code: str, pos: int) -> int:
    """Back over `public sealed partial` to where the attributes end."""
    while True:
        m = re.search(r"(public|internal|sealed|abstract|partial)\s*$", code[max(0, pos - 40):pos])
        if not m:
            return pos
        pos = max(0, pos - 40) + m.start()
