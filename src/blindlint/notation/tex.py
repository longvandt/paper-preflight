"""LaTeX plumbing for the notation checks.

- `flatten` puts a multi-file project back in reading order (following `\\input`, `\\include`, `\\subfile`,
  `\\import`) and remembers, for every character, which file and line it came from.
- `collect_macros` reads `\\newcommand`-style definitions, so `\\vx` can be expanded to `\\bm{x}` before symbols are
  compared.
- `math_spans` finds inline and display math.

Everything is linear in the size of the document, so a 200-page thesis split over dozens of files is fine.
"""

from __future__ import annotations

import bisect
import posixpath
import re
from dataclasses import dataclass, field

from ..model import Document, Location

# --------------------------------------------------------------------------- reading order

_INCLUDE_RE = re.compile(
    r"\\(?:input|include|subfile)\s*\{([^}]+)\}|\\(?:sub)?(?:import|inputfrom|includefrom)\*?\s*\{([^}]*)\}\s*\{([^}]+)\}"
)


@dataclass
class Flat:
    """A document in reading order: one string plus a map back to (file, line)."""

    text: str
    seg_starts: list[int]  # global offset where each segment starts
    segs: list[tuple[str, int, list[int]]]  # (file, local offset of the segment start, line starts of that file)
    body_start: int = 0  # offset of \begin{document}, 0 if none
    files: list[str] = field(default_factory=list)

    def locate(self, offset: int) -> Location:
        i = max(0, bisect.bisect_right(self.seg_starts, offset) - 1)
        if not self.segs:
            return Location("document")
        file, local0, line_starts = self.segs[i]
        local = local0 + (offset - self.seg_starts[i])
        return Location(file, line=bisect.bisect_right(line_starts, local))


def _line_starts(src: str) -> list[int]:
    return [0] + [m.end() for m in re.finditer("\n", src)]


def flatten(doc: Document) -> Flat:
    files = doc.tex_files
    if not files:
        return Flat("", [], [])
    main = next(iter(files))
    starts_cache: dict[str, list[int]] = {}
    parts: list[str] = []
    seg_starts: list[int] = []
    segs: list[tuple[str, int, list[int]]] = []
    pos = 0
    seen: list[str] = []
    stack: set[str] = set()

    def resolve(name: str, including: str, base: str = "") -> str | None:
        name = name.strip()
        here = posixpath.dirname(including)
        for cand in (
            posixpath.join(base, name),
            posixpath.join(base, name) + ".tex",
            posixpath.join(here, base, name),
            posixpath.join(here, base, name) + ".tex",
        ):
            cand = posixpath.normpath(cand)
            if cand in files:
                return cand
        return None

    def emit(rel: str, a: int, b: int) -> None:
        nonlocal pos
        if b <= a:
            return
        seg_starts.append(pos)
        segs.append((rel, a, starts_cache[rel]))
        parts.append(files[rel][a:b])
        pos += b - a

    def visit(rel: str) -> None:
        if rel in stack or len(stack) > 50:
            return
        stack.add(rel)
        if rel not in starts_cache:
            starts_cache[rel] = _line_starts(files[rel])
            seen.append(rel)
        src = files[rel]
        last = 0
        for m in _INCLUDE_RE.finditer(src):
            if m.group(1) is not None:
                target = resolve(m.group(1), rel)
            else:
                target = resolve(m.group(3), rel, m.group(2) or "")
            if target is None:
                continue
            emit(rel, last, m.start())
            emit_space(rel, m.start())
            visit(target)
            last = m.end()
        emit(rel, last, len(src))
        stack.discard(rel)

    def emit_space(rel: str, at: int) -> None:
        nonlocal pos
        seg_starts.append(pos)
        segs.append((rel, at, starts_cache[rel]))
        parts.append(" ")
        pos += 1

    visit(main)
    # Files that are never \input from the main file (e.g. a chapter list built by a loop) still count, at the end.
    for rel in files:
        if rel not in starts_cache:
            visit(rel)
    text = blank_ignored("".join(parts))
    m = re.search(r"\\begin\s*\{document\}", text)
    return Flat(text, seg_starts, segs, body_start=m.end() if m else 0, files=seen)


_VERBATIM_ENVS = r"verbatim\*?|Verbatim\*?|lstlisting|minted|comment|filecontents\*?|alltt|tikzpicture|forest|pgfpicture|asy|asydef|pspicture|picture"
_BLANK_RES = [
    re.compile(r"\\begin\s*\{(" + _VERBATIM_ENVS + r")\}.*?\\end\s*\{\1\}", re.S),
    re.compile(r"\\iffalse\b.*?\\fi\b", re.S),
    re.compile(r"\\verb\*?(.).*?\1"),
    re.compile(
        r"\\(?:url|href|label|ref|eqref|cref|Cref|autoref|pageref|cite[a-zA-Z]*|bibliography|includegraphics)\*?(?:\[[^\]]*\])*\{[^}]*\}"
    ),
]


def blank_ignored(text: str) -> str:
    """Replace verbatim blocks, \\iffalse blocks, labels, refs and citations by spaces (same length)."""

    def blank(m: re.Match) -> str:
        return re.sub(r"[^\n]", " ", m.group(0))

    for r in _BLANK_RES:
        text = r.sub(blank, text)
    # \href{url}{text}: keep the text, drop the URL (already blanked as \href{...}).
    return text


# --------------------------------------------------------------------------- brace helpers


def skip_ws(s: str, i: int) -> int:
    n = len(s)
    while i < n and s[i] in " \t\n\r":
        i += 1
    return i


def read_group(s: str, i: int) -> tuple[str, int] | None:
    """If s[i] (after spaces) opens a {...} group, return its content and the index after it."""
    i = skip_ws(s, i)
    if i >= len(s) or s[i] != "{":
        return None
    depth = 0
    j = i
    n = len(s)
    while j < n:
        c = s[j]
        if c == "\\":
            j += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return s[i + 1 : j], j + 1
        j += 1
    return None


def read_arg(s: str, i: int) -> tuple[str, int] | None:
    """A macro argument: a {group}, a control sequence, or one character."""
    i = skip_ws(s, i)
    if i >= len(s):
        return None
    if s[i] == "{":
        return read_group(s, i)
    if s[i] == "\\":
        m = re.match(r"\\(?:[A-Za-z@]+|.)", s[i:])
        if m:
            return m.group(0), i + m.end()
    if s[i] in "}":
        return None
    return s[i], i + 1


def read_optional(s: str, i: int) -> tuple[str, int] | None:
    i = skip_ws(s, i)
    if i >= len(s) or s[i] != "[":
        return None
    depth = 0
    for j in range(i, len(s)):
        if s[j] == "{":
            depth += 1
        elif s[j] == "}":
            depth -= 1
        elif s[j] == "]" and depth == 0:
            return s[i + 1 : j], j + 1
    return None


# --------------------------------------------------------------------------- macros


@dataclass
class Macro:
    name: str  # without backslash
    nargs: int
    body: str
    default: str | None  # default for an optional first argument
    offset: int  # where it was defined (global offset)
    how: str  # newcommand, renewcommand, def, DeclareMathOperator, ...
    operator: bool = False  # \DeclareMathOperator or \operatorname body: never a symbol


_DEF_RE = re.compile(
    r"\\(newcommand|renewcommand|providecommand|DeclareRobustCommand|DeclareMathOperator|def|gdef|edef|xdef|let"
    r"|NewDocumentCommand|RenewDocumentCommand|DeclareDocumentCommand)\b(\*?)"
)


def collect_macros(text: str, extra_sources: list[str] = ()) -> tuple[dict[str, Macro], list[list[Macro]]]:
    """Return the effective macros (first definition wins for \\providecommand, last otherwise) and, per name,
    every definition (to spot one macro defined two ways)."""
    macros: dict[str, Macro] = {}
    history: dict[str, list[Macro]] = {}
    for source, base in [(t, -1) for t in extra_sources] + [(text, 0)]:
        for m in _DEF_RE.finditer(source):
            mac = _parse_def(source, m)
            if mac is None:
                continue
            mac.offset = m.start() if base == 0 else -1
            history.setdefault(mac.name, []).append(mac)
            if mac.how == "providecommand" and mac.name in macros:
                continue
            macros[mac.name] = mac
    return macros, [h for h in history.values() if len(h) > 1]


def _parse_def(s: str, m: re.Match) -> Macro | None:
    how = m.group(1)
    i = m.end()
    if how in ("def", "gdef", "edef", "xdef"):
        nm = re.match(r"\s*\\([A-Za-z@]+)", s[i:])
        if not nm:
            return None
        name = nm.group(1)
        i += nm.end()
        params = re.match(r"(?:#\d)*", s[i:])
        nargs = params.group(0).count("#")
        i += params.end()
        g = read_group(s, i)
        if g is None:
            return None
        return Macro(name, nargs, g[0], None, 0, how)
    if how == "let":
        nm = re.match(r"\s*\\([A-Za-z@]+)\s*=?\s*(\\[A-Za-z@]+|.)", s[i:])
        if not nm:
            return None
        return Macro(nm.group(1), 0, nm.group(2), None, 0, how)
    # \newcommand{\name}[n][default]{body} or \newcommand\name...
    a = read_arg(s, i)
    if a is None:
        return None
    name, i = a
    name = name.strip()
    if not name.startswith("\\"):
        return None
    name = name[1:]
    if not re.fullmatch(r"[A-Za-z@]+", name):
        return None
    if how.endswith("DocumentCommand"):
        spec = read_group(s, i)
        if spec is None:
            return None
        nargs = len(re.findall(r"[mMrRdDoOgGeEtsbv]", spec[0]))
        g = read_group(s, spec[1])
        if g is None:
            return None
        return Macro(name, nargs, g[0], None, 0, "newcommand")
    if how == "DeclareMathOperator":
        g = read_group(s, i)
        if g is None:
            return None
        return Macro(name, 0, r"\operatorname{" + g[0] + "}", None, 0, how, operator=True)
    nargs = 0
    default = None
    opt = read_optional(s, i)
    if opt is not None:
        try:
            nargs = int(opt[0].strip())
        except ValueError:
            return None
        i = opt[1]
        opt2 = read_optional(s, i)
        if opt2 is not None:
            default = opt2[0]
            i = opt2[1]
    g = read_group(s, i)
    if g is None:
        return None
    body = g[0]
    op = bool(re.fullmatch(r"\s*\\(?:operatorname\*?|mathop)\s*\{.*\}\s*(?:\\nolimits|\\limits)?\s*", body, re.S))
    return Macro(name, nargs, body, default, 0, how, operator=op)


_CS_RE = re.compile(r"\\([A-Za-z@]+)\*?|\\.")
_DROP_IN_BODY = re.compile(r"\\(?:xspace|ensuremath|relax|protect|nobreak|@ifnextchar)\b\s*")


def expand(s: str, macros: dict[str, Macro], depth: int = 0, budget: list[int] | None = None) -> str:
    """Expand user macros in a math string. Bounded in depth and output size, so a recursive macro cannot hang."""
    if budget is None:
        budget = [max(4000, 20 * len(s))]
    if depth > 8 or "\\" not in s:
        return s
    out: list[str] = []
    i = 0
    n = len(s)
    changed = False
    while i < n:
        j = s.find("\\", i)
        if j < 0:
            out.append(s[i:])
            break
        out.append(s[i:j])
        m = _CS_RE.match(s, j)
        name = m.group(1) if m else None
        mac = macros.get(name) if name else None
        if mac is None or mac.how == "let" and mac.body == "\\" + name:
            out.append(m.group(0) if m else s[j])
            i = j + (m.end() - j if m else 1)
            continue
        k = m.end()
        args: list[str] = []
        if mac.default is not None:
            opt = read_optional(s, k)
            if opt is not None:
                args.append(opt[0])
                k = opt[1]
            else:
                args.append(mac.default)
        while len(args) < mac.nargs:
            a = read_arg(s, k)
            if a is None:
                break
            args.append(a[0])
            k = a[1]
        body = _DROP_IN_BODY.sub("", mac.body)
        for idx, val in enumerate(args, start=1):
            body = body.replace(f"#{idx}", val)
        budget[0] -= len(body)
        if budget[0] < 0:
            out.append(s[j:])
            break
        # Keep a following letter from gluing onto a body that ends in a control word.
        out.append("{" + body + "}" if not mac.operator else " " + body + " ")
        changed = True
        i = k
    res = "".join(out)
    return expand(res, macros, depth + 1, budget) if changed else res


# --------------------------------------------------------------------------- math spans

_DISPLAY_ENVS = r"equation|align|alignat|flalign|gather|multline|eqnarray|displaymath|math|dmath|dgroup|IEEEeqnarray|subequations"
_ENV_RE = re.compile(r"\\begin\s*\{(" + _DISPLAY_ENVS + r")(\*?)\}")
# Text inside math that is prose, not symbols.
_MATH_TEXT_RE = re.compile(
    r"\\(?:text|textrm|textit|textbf|textsf|texttt|textnormal|mbox|hbox|intertext|shortintertext|tag)\*?\s*\{"
)


@dataclass
class MathSpan:
    start: int  # offset of the opening delimiter
    end: int  # offset after the closing delimiter
    body_start: int
    body: str
    display: bool
    env: str = ""


def math_spans(text: str, start: int = 0) -> list[MathSpan]:
    """Inline ($...$, \\(...\\)) and display ($$, \\[...\\], equation-like environments) math, in order."""
    spans: list[MathSpan] = []
    n = len(text)
    i = start
    while i < n:
        c = text[i]
        if c == "\\":
            if text.startswith("\\(", i) or text.startswith("\\[", i):
                close = "\\)" if text[i + 1] == "(" else "\\]"
                j = text.find(close, i + 2)
                if j < 0:
                    break
                spans.append(MathSpan(i, j + 2, i + 2, text[i + 2 : j], text[i + 1] == "["))
                i = j + 2
                continue
            if text.startswith("\\begin", i):
                m = _ENV_RE.match(text, i)
                if m:
                    env = m.group(1) + m.group(2)
                    end_re = re.compile(r"\\end\s*\{" + re.escape(env) + r"\}")
                    e = end_re.search(text, m.end())
                    if e is None:
                        break
                    spans.append(MathSpan(i, e.end(), m.end(), text[m.end() : e.start()], True, env))
                    i = e.end()
                    continue
            i += 2
            continue
        if c == "$":
            if text.startswith("$$", i):
                j = text.find("$$", i + 2)
                if j < 0:
                    break
                spans.append(MathSpan(i, j + 2, i + 2, text[i + 2 : j], True))
                i = j + 2
                continue
            j = i + 1
            while j < n:
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == "$":
                    break
                if text[j] == "\n" and text.startswith("\n", j + 1):  # a blank line ends a broken $...
                    break
                j += 1
            if j >= n or text[j] != "$":
                i += 1
                continue
            spans.append(MathSpan(i, j + 1, i + 1, text[i + 1 : j], False))
            i = j + 1
            continue
        i += 1
    return spans
