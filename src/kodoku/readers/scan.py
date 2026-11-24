"""For languages with no grammar installed (C#, Groovy): mask comments and strings, keep every position."""

from __future__ import annotations

import re

_TOKENS = {
    "csharp": re.compile(r'//[^\n]*|/\*.*?(?:\*/|\Z)|@\$?"(?:""|[^"])*"|\$?"(?:\\.|[^"\\\n])*"|'
                         r"'(?:\\[^'\n]{1,8}|[^'\\\n])'", re.S),
    "groovy": re.compile(r"//[^\n]*|/\*.*?(?:\*/|\Z)|\"\"\".*?\"\"\"|'''.*?'''|\"(?:\\.|[^\"\\\n])*\"|"
                         r"'(?:\\.|[^'\\\n])*'", re.S),
}


def mask(src: str, lang: str) -> str:
    """Same length as `src`: comments are spaces, the inside of strings is `x`."""
    def hide(m: re.Match) -> str:
        s = m.group()
        if s.startswith(("//", "/*")):
            return re.sub(r"[^\n]", " ", s)
        return s[0] + re.sub(r"[^\n]", "x", s[1:-1]) + s[-1]
    return _TOKENS[lang].sub(hide, src)


def block_end(code: str, opened: int) -> int:
    """Position of the brace that closes the one at `opened`, or the end of the text."""
    depth = 0
    for i in range(opened, len(code)):
        depth += (code[i] == "{") - (code[i] == "}")
        if depth == 0:
            return i
    return len(code)
