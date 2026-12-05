"""Read the symbols out of one math expression.

A *symbol* is a letter or Greek letter with its style and accent: `x`, `\\mathbf{x}`, `\\hat{\\theta}`,
`\\mathcal{L}`. Two things change the key on top of that, because authors use them to name new quantities:
a textual subscript (`L_{\\text{CE}}`, `W_{\\mathrm{enc}}`) and a star or prime (`x^{*}`, `x'`). Index subscripts
(`x_i`, `W^{(l)}`) do not: `x_i` is a use of `x`.

Symbols that only appear inside sub- and superscripts are indices, and symbols bound in the same expression
(`\\sum_{i}`, `\\max_{\\theta}`, `\\forall x`, `\\int f(x)\\,dx`, `\\{x : ...\\}`) are local; neither counts as a use.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

GREEK = {
    "alpha", "beta", "gamma", "delta", "epsilon", "varepsilon", "zeta", "eta", "theta", "vartheta", "iota", "kappa",
    "varkappa", "lambda", "mu", "nu", "xi", "omicron", "pi", "varpi", "rho", "varrho", "sigma", "varsigma", "tau",
    "upsilon", "phi", "varphi", "chi", "psi", "omega", "Gamma", "Delta", "Theta", "Lambda", "Xi", "Pi", "Sigma",
    "Upsilon", "Phi", "Psi", "Omega", "varGamma", "varDelta", "varTheta", "varLambda", "varXi", "varPi", "varSigma",
    "varUpsilon", "varPhi", "varPsi", "varOmega", "ell", "digamma", "hbar", "imath", "jmath",
}  # fmt: skip
LOWER_GREEK = {g for g in GREEK if g[0].islower() and not g.startswith("var")} | {
    "varepsilon", "vartheta", "varphi", "varrho", "varsigma", "varpi", "varkappa"}  # fmt: skip
LOWER_GREEK -= {"ell", "hbar", "imath", "jmath", "digamma"}

# Style command -> canonical style. \bm and \boldsymbol look the same (bold italic); \mathbf is bold upright.
STYLES = {
    "mathbf": "mathbf", "textbf": "mathbf", "mathbfup": "mathbf", "symbf": "mathbf", "bf": "mathbf", "bfseries": "mathbf",
    "bm": "bm", "boldsymbol": "bm", "pmb": "bm", "mathbfit": "bm", "symbfit": "bm", "bmath": "bm",
    "mathcal": "mathcal", "cal": "mathcal", "mathscr": "mathscr", "scr": "mathscr", "euscr": "mathscr",
    "mathbb": "mathbb", "mathbbm": "mathbb", "mathds": "mathbb", "bbm": "mathbb", "Bbb": "mathbb", "symbb": "mathbb",
    "mathfrak": "mathfrak", "frak": "mathfrak", "mathsf": "mathsf", "sf": "mathsf", "symsf": "mathsf",
    "mathrm": "mathrm", "rm": "mathrm", "textrm": "mathrm", "textup": "mathrm", "mathup": "mathrm", "symup": "mathrm",
    "mathtt": "mathtt", "tt": "mathtt", "texttt": "mathtt", "mathit": "", "textit": "", "it": "", "mathnormal": "",
    "symit": "", "textnormal": "mathrm", "mathsfit": "mathsf", "mathbfcal": "mathcal", "bsf": "mathsf",
}  # fmt: skip
SWITCHES = {"bf", "cal", "rm", "sf", "tt", "it", "scr", "frak", "Bbb", "bfseries"}
# How the style family reads on the page, for "same letter, different style" checks.
BOLD_FAMILY = {"mathbf": "upright bold (\\mathbf)", "bm": "italic bold (\\bm or \\boldsymbol)"}

ACCENTS = {
    "hat": "hat", "widehat": "hat", "tilde": "tilde", "widetilde": "tilde", "bar": "bar", "overline": "bar",
    "vec": "vec", "overrightarrow": "vec", "dot": "dot", "ddot": "ddot", "dddot": "dddot", "check": "check",
    "widecheck": "check", "breve": "breve", "acute": "acute", "grave": "grave", "mathring": "mathring",
    "underline": "underline", "underbar": "underline", "wideparen": "wideparen",
}  # fmt: skip
TEXT_CMDS = {
    "text", "textrm", "textit", "textbf", "textsf", "texttt", "textnormal", "mbox", "hbox", "intertext",
    "shortintertext", "tag", "textup", "textsc", "emph", "label", "operatorname", "mathop", "textmd", "fbox",
}  # fmt: skip
# Words in these read as upright operator names; italic runs read as products of letters.
UPRIGHT_WORD_CMDS = {"mathrm": "\\mathrm", "text": "\\text", "textrm": "\\text", "textnormal": "\\text", "mbox": "\\text",
                     "textup": "\\text", "operatorname": "\\operatorname", "mathop": "\\operatorname", "rm": "\\mathrm"}  # fmt: skip
WORD_FAMILY = {"\\mathrm": "upright", "\\text": "upright", "\\operatorname": "upright", "italic": "italic",
               "\\mathit": "italic", "\\mathsf": "sans-serif", "\\textsf": "sans-serif", "\\mathtt": "typewriter",
               "\\texttt": "typewriter", "\\mathbf": "bold", "\\textbf": "bold"}  # fmt: skip
BIG_OPS = {
    "sum", "prod", "coprod", "max", "min", "sup", "inf", "argmax", "argmin", "arg", "lim", "liminf", "limsup",
    "bigcup", "bigcap", "bigoplus", "bigotimes", "bigvee", "bigwedge", "int", "iint", "iiint", "oint", "E",
    "Pr", "esssup", "operatorname", "mathop", "minimize", "maximize", "underset", "max_", "sumop",
}  # fmt: skip
RELATIONS = {
    "=", "<", ">", ":", "\\in", "\\notin", "\\sim", "\\le", "\\leq", "\\ge", "\\geq", "\\leqslant", "\\geqslant",
    "\\coloneqq", "\\coloneq", "\\triangleq", "\\equiv", "\\approx", "\\propto", "\\subset", "\\subseteq",
    "\\supset", "\\supseteq", "\\to", "\\rightarrow", "\\mapsto", "\\neq", "\\ne", "\\simeq", "\\cong", "\\defeq",
    "\\eqqcolon", "\\stackrel", "\\overset", "\\eqdef", "\\doteq", "\\ll", "\\gg", "\\perp", "\\models", "\\vdash",
    "\\iff", "\\implies", "\\Rightarrow", "\\Leftrightarrow", "\\gets", "\\leftarrow", "\\sqsubseteq", "\\prec",
    "\\succ", "\\preceq", "\\succeq", "\\mid", "\\vcentcolon", "\\colon",
}  # fmt: skip
DEF_RELATIONS = {"\\coloneqq", "\\coloneq", "\\triangleq", "\\defeq", "\\eqdef", ":=", "\\stackrel", "\\overset", "\\doteq"}
TRANSPOSE = {"\\top": "^{\\top}", "\\intercal": "^{\\intercal}", "\\mathsf{T}": "^{\\mathsf{T}}", "\\mathrm{T}": "^{\\mathrm{T}}",
             "\\textsf{T}": "^{\\mathsf{T}}", "\\rm T": "^{\\mathrm{T}}", "\\sf T": "^{\\mathsf{T}}", "\\mathtt{T}": "^{\\mathtt{T}}",
             "\\T": "^{\\top}", "\\transpose": "^{\\top}", "\\tp": "^{\\top}"}  # fmt: skip
EXPECTATIONS = {
    "\\mathbb{E}",
    "\\mathbb{P}",
    "\\mathbb{V}",
    "E",
    "P",
    "\\mathrm{E}",
    "\\mathrm{P}",
    "\\mathbf{E}",
    "\\mathcal{E}",
}
STAR = {"*", "\\star", "\\ast", "\\prime", "\\dagger", "\\circ", "\\natural", "\\sharp", "\\flat", "+", "-"}

_TOKEN_RE = re.compile(r"\\[A-Za-z@]+\*?|\\.|[A-Za-z]|\d+(?:\.\d+)?|'+|\S", re.S)


@dataclass
class Atom:
    key: str  # canonical symbol, e.g. "\\mathbf{x}", "L_{\\text{CE}}"
    base: str  # "x", "\\theta"
    style: str  # canonical style ("" for italic)
    raw_style: str  # command actually used, e.g. "boldsymbol"
    accent: str
    offset: int  # offset inside the math body
    in_script: bool
    before_rel: bool  # appears before the first top-level relation of the expression
    named: str = ""  # textual subscript
    mod: str = ""  # star or prime
    sub: str = ""  # a constant subscript that picks out a specific object: x_0, p_\\theta, W_Q (not x_i, x_{t+1})

    scripts: str = ""  # every sub- and superscript as written, e.g. "_{t}^{(l)}"

    @property
    def written(self) -> str:
        return self.key + self.scripts

    @property
    def form(self) -> str:
        return f"{self.key}_{{{self.sub}}}" if self.sub else self.key

    @property
    def parent(self) -> str:
        """The plain styled letter: \\hat{x}_{\\text{a}}^{*} -> x."""
        return styled(self.base, self.style)


@dataclass
class MathInfo:
    atoms: list[Atom] = field(default_factory=list)
    bound: set[str] = field(default_factory=set)
    first_rel: str | None = None
    words: list[tuple[str, str]] = field(default_factory=list)  # (word, command family) for operator names
    transposes: list[str] = field(default_factory=list)
    greek_bold_mathbf: list[str] = field(default_factory=list)  # \mathbf on lowercase Greek (no effect)
    has_int: bool = False

    def uses(self) -> list[Atom]:
        return [a for a in self.atoms if not a.in_script and a.key not in self.bound and a.parent not in self.bound]


def styled(base: str, style: str) -> str:
    return f"\\{style}{{{base}}}" if style else base


def tokenize(s: str) -> list[tuple[str, int]]:
    return [(m.group(0), m.start()) for m in _TOKEN_RE.finditer(s)]


def _match_brace(toks: list[tuple[str, int]], i: int) -> int:
    """Index of the '}' matching the '{' at toks[i] (or the last token)."""
    depth = 0
    for j in range(i, len(toks)):
        t = toks[j][0]
        if t == "{":
            depth += 1
        elif t == "}":
            depth -= 1
            if depth == 0:
                return j
    return len(toks) - 1


def _arg_span(toks: list[tuple[str, int]], i: int) -> tuple[int, int, int]:
    """Argument starting at toks[i]: returns (first, end_exclusive, next_index)."""
    if i >= len(toks):
        return i, i, i
    if toks[i][0] == "{":
        j = _match_brace(toks, i)
        return i + 1, j, j + 1
    t = toks[i][0]
    if (
        t.startswith("\\")
        and i + 1 < len(toks)
        and toks[i + 1][0] == "{"
        and (t[1:].rstrip("*") in TEXT_CMDS or t[1:] in STYLES or t[1:] in ACCENTS)
    ):
        j = _match_brace(toks, i + 1)  # p_\textrm{data}: the command and its argument
        return i, j + 1, j + 1
    return i, i + 1, i + 1


def _plain(toks: list[tuple[str, int]], a: int, b: int) -> str:
    return "".join(t for t, _ in toks[a:b]).strip()


def _is_letter(t: str) -> bool:
    return len(t) == 1 and t.isascii() and t.isalpha()


def _is_greek(t: str) -> bool:
    return t.startswith("\\") and t[1:] in GREEK


def _textual(toks: list[tuple[str, int]], a: int, b: int) -> str | None:
    """A subscript that names something (\\text{CE}, \\mathrm{enc}, max, {\\rm train}) rather than an index."""
    if b - a <= 0:
        return None
    first = toks[a][0]
    if first.startswith("\\") and first[1:].rstrip("*") in (
        TEXT_CMDS | {"mathrm", "rm", "mathsf", "textsf", "mathtt", "texttt", "mathit", "textsc", "sf"}
    ):
        inner = re.sub(r"\\[A-Za-z]+\*?|[{}\\]", "", _plain(toks, a, b)).strip()
        return inner or None
    if all(_is_letter(t) for t, _ in toks[a:b]) and b - a >= 3:
        return _plain(toks, a, b)
    if b - a == 1 and first.startswith("\\") and first[1:] in ("max", "min", "sup", "inf", "text", "rm"):
        return first[1:]
    return None


_INDEX_LETTERS = set("ijklmnpqrstuvwxyzabcdefgh")


def _literal_sub(toks: list[tuple[str, int]], a: int, b: int) -> str:
    """'' for index subscripts (i, t+1, ij, (l)), the subscript itself for constants (0, \\theta, Q, \\mathbf{x})."""
    parts = [t for t, _ in toks[a:b]]
    if not parts:
        return ""
    if all(
        len(p) == 1 and p.islower() and p in _INDEX_LETTERS or p in ("+", "-", ",", "(", ")", "1", "2") for p in parts
    ) and any(p.isalpha() for p in parts):
        return ""
    return "".join(parts)


class _Parser:
    def __init__(self, body: str):
        self.toks = tokenize(body)
        self.info = MathInfo()
        self.rel_seen = False
        self.info.has_int = any(t in ("\\int", "\\iint", "\\iiint", "\\oint") for t, _ in self.toks)

    # Walk toks[a:b]. `style` is a style inherited from an enclosing \mathbf{...}; `binder` collects atoms that a
    # big operator subscript or a quantifier binds.
    def walk(self, a: int, b: int, in_script: bool, style: str = "", raw_style: str = "", top: bool = False) -> None:
        toks = self.toks
        i = a
        last_bigop = False
        binding = 0  # >0: atoms until the next relation or comma are bound (\forall x, \exists y)
        setbuilder = False
        while i < b:
            t, off = toks[i]
            name = t[1:].rstrip("*") if t.startswith("\\") else None

            if not in_script and (t in RELATIONS or (t == ":" and i + 1 < b and toks[i + 1][0] == "=")):
                if not self.rel_seen:
                    self.rel_seen = True
                    self.info.first_rel = ":=" if t == ":" and toks[i + 1][0] == "=" else t
            if t in RELATIONS or t in (";", "\\quad", "\\qquad", "\\text", "&", "\\\\") or (t == "," and binding == 1):
                binding = 0 if t != "," else binding  # \forall n, m binds both
                if setbuilder and t in (":", "\\mid", "|"):
                    setbuilder = False

            if t == "{":
                j = _match_brace(toks, i)
                # Old-style switches: {\bf x}, {\cal L}, {\rm d}
                before = len(self.info.atoms)
                if i + 1 < j and toks[i + 1][0].startswith("\\") and toks[i + 1][0][1:] in SWITCHES:
                    sw = toks[i + 1][0][1:]
                    self.walk(i + 2, j, in_script, STYLES[sw], sw)
                else:
                    self.walk(i + 1, j, in_script, style, raw_style)
                new = self.info.atoms[before:]
                i = self._scripts(j + 1, b, new[0] if len(new) == 1 else None, in_script)
                last_bigop = False
                continue
            if t in ("^", "_"):
                s0, s1, nxt = _arg_span(toks, i + 1)
                before = len(self.info.atoms)
                self.walk(s0, s1, True)
                if last_bigop and t == "_":
                    self._bind_from(before)
                i = nxt
                continue
            if name in ("left", "right", "big", "Big", "bigg", "Bigg", "bigl", "bigr", "Bigl", "Bigr", "middle"):
                i += 1
                if i < b and toks[i][0] == "\\{" and name == "left":
                    setbuilder = True
                    binding = 1
                    i += 1
                continue
            if t == "\\{":
                setbuilder = True
                binding = 1
                i += 1
                continue
            if (
                name in TEXT_CMDS
                or name in ("textsf", "texttt", "textbf", "textit")
                or name
                in (
                    "operatorname",
                    "mathop",
                )
            ):
                s0, s1, nxt = _arg_span(toks, i + 1)
                word = re.sub(r"\\[,;:! ]|\\[A-Za-z]+|[{}\\]", "", _plain(toks, s0, s1)).strip()
                fam = UPRIGHT_WORD_CMDS.get(name) or {
                    "textsf": "\\textsf",
                    "texttt": "\\texttt",
                    "textbf": "\\textbf",
                    "textit": "\\mathit",
                }.get(name)
                if fam and re.fullmatch(r"[A-Za-z][A-Za-z-]+", word):
                    self.info.words.append((word, fam))
                last_bigop = (
                    name in ("operatorname", "mathop") and t.endswith("*") or word in ("argmax", "argmin", "arg max", "arg min")
                )
                i = nxt
                continue
            if name in ("begin", "end"):
                # \begin{array}{lcl}: the environment name and column spec are not symbols
                s0, s1, nxt = _arg_span(toks, i + 1)
                env = _plain(toks, s0, s1).rstrip("*")
                if name == "begin" and env in ("array", "subarray", "tabular", "alignat", "alignedat", "matrix*", "tabularx"):
                    nxt = _arg_span(toks, nxt)[2]
                i = nxt
                continue
            if name in SWITCHES:
                style, raw_style = STYLES[name], name  # {x^{\rm odd}}: the switch applies to the rest of the group
                i += 1
                continue
            if name in ("forall", "exists", "nexists"):
                binding = 1
                i += 1
                continue
            if name in STYLES and name not in SWITCHES:
                s0, s1, nxt = _arg_span(toks, i + 1)
                inner = [x for x, _ in toks[s0:s1]]
                if s1 - s0 >= 2 and all(_is_letter(x) for x in inner):
                    # \mathrm{softmax}, \mathcal{GM}: a name, not a product of letters
                    word = "".join(inner)
                    fam = {
                        "mathrm": "\\mathrm",
                        "mathsf": "\\mathsf",
                        "mathtt": "\\mathtt",
                        "mathbf": "\\mathbf",
                        "": "\\mathit",
                    }.get(STYLES[name])
                    if fam:
                        self.info.words.append((word, fam))
                    i = nxt
                    nxt_i = self._scripts(nxt, b, None)
                    i = nxt_i
                    continue
                if name == "mathbf" and len(inner) == 1 and inner[0].startswith("\\") and inner[0][1:] in LOWER_GREEK:
                    self.info.greek_bold_mathbf.append(inner[0])
                self.walk(s0, s1, in_script, STYLES[name], name)
                i = nxt
                i = self._scripts(
                    i,
                    b,
                    self.info.atoms[-1]
                    if self.info.atoms and self.info.atoms[-1].offset >= toks[s0][1] - 1 and s1 > s0
                    else None,
                    in_script,
                    binding,
                )
                last_bigop = False
                continue
            if name in ACCENTS:
                s0, s1, nxt = _arg_span(toks, i + 1)
                before = len(self.info.atoms)
                self.walk(s0, s1, in_script, style, raw_style)
                new = self.info.atoms[before:]
                if len(new) == 1 and not new[0].accent:
                    at = new[0]
                    at.accent = ACCENTS[name]
                    at.key = f"\\{at.accent}{{{at.key}}}"
                    i = self._scripts(nxt, b, at, in_script, binding)
                else:
                    i = nxt
                last_bigop = False
                continue
            if t in ("\\Pi", "\\Sigma") and i + 1 < b and toks[i + 1][0] in ("_", "^"):
                s0, s1, _ = _arg_span(toks, i + 2)
                if any(x == "=" for x, _ in toks[s0:s1]) or toks[i + 1][0] == "^":
                    last_bigop = True  # \Pi_{i=1}^n: a product, not the symbol Pi
                    i += 1
                    continue
            if (
                t in ("\\Delta", "\\nabla", "\\delta")
                and i + 1 < b
                and (_is_letter(toks[i + 1][0]) or _is_greek(toks[i + 1][0]) or toks[i + 1][0][1:] in STYLES)
                and not (style or raw_style)
            ):
                i += 1  # \Delta W, \delta x: a change in W, not the symbol Delta times W
                continue
            if _is_letter(t) or _is_greek(t):
                # A run of three or more letters is a word in italics (softmax), not a product of symbols.
                if _is_letter(t):
                    j = i
                    while j < b and _is_letter(toks[j][0]) and (j == i or toks[j][1] == toks[j - 1][1] + 1):
                        j += 1
                    if (j - i >= 3 and not style) or (j - i >= 2 and style in ("mathrm", "mathsf", "mathtt")):
                        word = "".join(x for x, _ in toks[i:j])
                        fam = {"": "italic", "mathrm": "\\mathrm", "mathsf": "\\mathsf", "mathtt": "\\mathtt"}[style]
                        self.info.words.append((word, fam))
                        i = self._scripts(j, b, None)
                        continue
                    if (
                        t == "d"
                        and self.info.has_int
                        and not style
                        and i + 1 < b
                        and (_is_letter(toks[i + 1][0]) or _is_greek(toks[i + 1][0]) or toks[i + 1][0] == "\\")
                    ):
                        # differential: dx binds x
                        nxt_t = toks[i + 1][0]
                        self.info.bound.add(nxt_t)
                        i += 2
                        continue
                base = t
                at = Atom(styled(base, style), base, style, raw_style, "", off, in_script, not in_script and not self.rel_seen)
                if style == "mathrm" and base == "d" and self.info.has_int and i + 1 < b:
                    i += 1
                    nt = toks[i][0]
                    if _is_letter(nt) or _is_greek(nt):
                        self.info.bound.add(nt)
                        i += 1
                    continue
                self.info.atoms.append(at)
                if binding or setbuilder:
                    self.info.bound.add(at.key)
                i = self._scripts(i + 1, b, at, in_script, binding)
                last_bigop = False
                continue
            last_bigop = bool(name) and (name in BIG_OPS or name.startswith("arg"))
            if name in ("underset", "overset", "stackrel"):
                # \underset{x \in X}{\arg\min}: treat the first argument as a binder subscript
                s0, s1, nxt = _arg_span(toks, i + 1)
                if name == "underset":
                    before = len(self.info.atoms)
                    self.walk(s0, s1, True)
                    self._bind_from(before)
                elif name in ("overset", "stackrel") and top and not self.rel_seen:
                    self.rel_seen = True
                    self.info.first_rel = "\\stackrel"
                i = nxt
                continue
            if name in ("label", "tag", "ref", "eqref", "nonumber", "notag"):
                s0, s1, nxt = _arg_span(toks, i + 1) if name in ("label", "tag", "ref", "eqref") else (i, i, i + 1)
                i = nxt
                continue
            i += 1

    def _bind_from(self, before: int) -> None:
        # Only atoms before a relation inside the subscript are bound: \sum_{i=1} binds i, not 1.
        sub = self.info.atoms[before:]
        if not sub:
            return
        self.info.bound.add(sub[0].key)
        for at in sub[1:]:
            if at.offset > sub[0].offset and self._rel_between(sub[0].offset, at.offset):
                break
            self.info.bound.add(at.key)

    def _rel_between(self, a: int, b: int) -> bool:
        for t, off in self.toks:
            if a < off < b and (t in RELATIONS or t == ","):
                return t != ","
        return False

    def _scripts(self, i: int, b: int, at: Atom | None, in_script: bool = False, binding: int = 0) -> int:
        """Read scripts after an atom; textual subscripts and stars change its key, others are indices."""
        toks = self.toks
        while i < b:
            t = toks[i][0]
            if t.startswith("'"):
                if at is not None:
                    at.mod += "'" * len(t)
                    at.key += "'" * len(t)
                i += 1
                continue
            if t not in ("^", "_"):
                break
            s0, s1, nxt = _arg_span(toks, i + 1)
            arg = _plain(toks, s0, s1)
            if t == "^" and at is not None:
                norm = re.sub(r"\s+", "", arg)
                tr = TRANSPOSE.get(arg) or TRANSPOSE.get(norm)
                if tr is None and norm in ("T", "{T}") and (at.style in ("mathbf", "bm") or at.base.isupper()):
                    tr = "^{T}"
                if tr:
                    self.info.transposes.append(tr)
                    i = nxt
                    continue
                if norm in STAR:
                    mod = "^{" + ("\\star" if norm in ("*", "\\star", "\\ast") else norm) + "}"
                    at.mod += mod
                    at.key += mod
                    i = nxt
                    continue
            if t == "_" and at is not None and not at.named:
                name = _textual(toks, s0, s1)
                if name:
                    at.named = name
                    at.key += f"_{{\\text{{{name}}}}}"
                    i = nxt
                    continue
            if at is not None:
                at.scripts += f"{t}{{{arg}}}"
            if t == "_" and at is not None and not at.sub:
                at.sub = _literal_sub(toks, s0, s1)
            before = len(self.info.atoms)
            self.walk(s0, s1, True)
            if t == "_" and at is not None and at.key in EXPECTATIONS:
                self._bind_from(before)
            i = nxt
        return i


def parse_math(body: str) -> MathInfo:
    p = _Parser(body)
    p.walk(0, len(p.toks), False, top=True)
    return p.info
