"""Build a notation index for a LaTeX document: every symbol, where it is used and where it is defined."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from ..model import Document, Location
from . import meaning as M
from .symbols import ACCENTS, EXPECTATIONS, STYLES, MathInfo, parse_math
from .tex import Flat, Macro, collect_macros, expand, flatten, math_spans, read_group

# Symbols nobody defines: number sets, expectation, big-O, Euler's e, the differential d, standard distributions.
STANDARD = {
    "\\mathbb{R}", "\\mathbb{N}", "\\mathbb{Z}", "\\mathbb{Q}", "\\mathbb{C}", "\\mathbb{E}", "\\mathbb{P}",
    "\\mathbb{V}", "\\mathbb{1}", "\\mathbb{I}", "\\mathbf{1}", "\\mathbf{0}", "\\bm{1}", "\\bm{0}", "\\mathbb{S}",
    "\\mathbb{F}", "\\mathbb{T}", "e", "\\mathrm{e}", "\\mathrm{d}", "\\mathrm{i}", "\\mathrm{T}", "O", "\\mathcal{O}",
    "\\pi", "\\mathcal{N}", "\\mathcal{U}", "\\mathrm{E}", "\\mathrm{P}", "\\mathrm{Pr}", "E", "\\infty", "\\mathbb{B}",
    "\\mathbf{I}", "\\bm{I}", "I", "\\hbar", "\\imath", "\\jmath",
}  # fmt: skip

FLOAT_ENVS = r"figure|figure\*|table|table\*|wrapfigure|wraptable|subfigure|SCfigure|sidewaystable|sidewaysfigure|algorithm|algorithm\*|tcolorbox"
TITLE_RE = re.compile(
    r"\\(?:part|chapter|section|subsection|subsubsection|paragraph|subparagraph|caption|title|captionof)\*?(?:\[[^\]]*\])?\s*\{"
)
NOMENCLATURE_RE = re.compile(r"\\(?:nomenclature|nomenc|symbolentry|notation)(?:\[[^\]]*\])?\s*\{")
GLOSSARY_RE = re.compile(r"\\(?:newglossaryentry|newacronym)\s*\{[^}]*\}\s*\{")
TABULAR_RE = re.compile(r"\\begin\s*\{(tabular\*?|tabularx|longtable|tabulary|xltabular|tblr)\}")
PAR_RE = re.compile(r"\n[ \t]*\n")


@dataclass
class Definition:
    key: str
    offset: int
    meaning: str | None
    strong: bool
    how: str  # "let", "denote", "where", "appositive", ":=", "equation", "in", "table", ...
    form: str = ""  # key plus a constant subscript (p_\\theta), "" for the bare symbol
    written: str = ""  # exactly as written, with every script: x_{t}^{(l)}
    applied: bool = False  # written as a function value, f(x): describes the value more than the symbol

    def describe(self) -> str:
        return self.meaning or ""


@dataclass
class Use:
    offset: int
    span_end: int
    display: bool
    in_float: bool
    in_title: bool
    form: str = ""


@dataclass
class Symbol:
    key: str
    parent: str
    base: str
    style: str
    uses: list[Use] = field(default_factory=list)
    defs: list[Definition] = field(default_factory=list)

    @property
    def first_use(self) -> Use | None:
        return self.uses[0] if self.uses else None

    @property
    def strong_defs(self) -> list[Definition]:
        return [d for d in self.defs if d.strong]

    def best_meaning(self) -> str | None:
        """Prefer a clear definition of the symbol as written alone ("let $x$ denote"), then any clear one, then
        a passing mention ("the input $x$")."""
        bare = [d for d in self.defs if re.sub(r"\s+", "", d.written) == self.key]
        indexed = [d for d in self.defs if not d.form and "^" not in d.written[len(self.key) :]]  # x_i, not x^{\backslash d}
        pools = (
            [d for d in bare if d.strong],
            [d for d in indexed if d.strong],
            bare,
            [d for d in self.defs if d.strong],
            self.defs,
        )
        for pool in pools:
            for d in pool:
                if d.meaning:
                    return d.meaning
        return None


@dataclass
class NotationIndex:
    flat: Flat
    macros: dict[str, Macro]
    macro_conflicts: list[list[Macro]]
    symbols: dict[str, Symbol]
    styles: dict[str, Counter]  # base letter -> Counter(raw style command)
    style_first: dict[tuple[str, str], int]  # (base, raw style) -> first offset
    words: dict[str, dict[str, list[int]]]  # operator name -> family -> offsets
    transposes: dict[str, list[int]]
    greek_mathbf: dict[str, int]
    unicode_math: bool
    macro_uses_in_math: dict[str, list[int]]

    def locate(self, offset: int) -> Location:
        return self.flat.locate(offset)

    def snippet(self, offset: int, width: int = 50) -> str:
        t = self.flat.text
        a = max(0, offset - width)
        b = min(len(t), offset + width)
        s = re.sub(r"\s+", " ", t[a:b]).strip()
        return ("…" if a > 0 else "") + s + ("…" if b < len(t) else "")

    def related_defs(self, key: str) -> list[Definition]:
        """Definitions that cover `key`: its own, its plain letter's (x for \\hat{x}), and its bold letter's
        (a vector \\mathbf{x} covers its entries x_i)."""
        sym = self.symbols.get(key)
        if sym is None:
            return []
        out = list(sym.defs)
        keys = {sym.parent} - {key}
        if not sym.style:
            keys |= {f"\\mathbf{{{sym.base}}}", f"\\bm{{{sym.base}}}"}
        for k in keys:
            if k in self.symbols:
                out += self.symbols[k].defs
        return out

    def is_defined(self, key: str) -> bool:
        return bool(self.related_defs(key))

    def first_def(self, key: str) -> Definition | None:
        cands = self.related_defs(key)
        return min(cands, key=lambda d: d.offset) if cands else None


_CACHE: dict[int, tuple[Document, NotationIndex]] = {}


def get_index(doc: Document) -> NotationIndex:
    hit = _CACHE.get(id(doc))
    if hit and hit[0] is doc:
        return hit[1]
    idx = build_index(doc)
    _CACHE.clear()  # keep one document; rules for the same document run back to back
    _CACHE[id(doc)] = (doc, idx)
    return idx


def _ranges(text: str, begin_re: re.Pattern | str, start: int = 0) -> list[tuple[int, int]]:
    out = []
    pat = re.compile(r"\\begin\s*\{(" + begin_re + r")\}") if isinstance(begin_re, str) else begin_re
    for m in pat.finditer(text, start):
        e = re.compile(r"\\end\s*\{" + re.escape(m.group(1)) + r"\}").search(text, m.end())
        out.append((m.start(), e.end() if e else len(text)))
    return out


def _group_ranges(text: str, cmd_re: re.Pattern, start: int = 0) -> list[tuple[int, int]]:
    out = []
    for m in cmd_re.finditer(text, start):
        g = read_group(text, m.end() - 1)
        if g:
            out.append((m.start(), g[1]))
    return out


def _inside(ranges: list[tuple[int, int]], pos: int) -> bool:
    """`ranges` sorted by start; environments nest only a few levels deep, so a short scan back is enough."""
    import bisect

    i = bisect.bisect_right(ranges, (pos, float("inf"))) - 1
    for j in range(i, max(-1, i - 8), -1):
        a, b = ranges[j]
        if a <= pos < b:
            return True
    return False


def _local_sty(doc: Document, text: str) -> list[str]:
    root = doc.path if doc.path.is_dir() else doc.path.parent
    out = []
    for m in re.finditer(r"\\(?:usepackage|RequirePackage)\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}", text):
        for name in m.group(1).split(","):
            name = name.strip()
            for p in (root / f"{name}.sty", *root.glob(f"*/{name}.sty")):
                if p.is_file():
                    try:
                        out.append(p.read_text(encoding="utf-8", errors="replace"))
                    except OSError:
                        pass
                    break
    return out


def build_index(doc: Document) -> NotationIndex:
    flat = flatten(doc)
    text = flat.text
    sty = _local_sty(doc, text[: flat.body_start or len(text)]) if doc.path.exists() else []
    macros, conflicts = collect_macros(text, sty)
    unicode_math = bool(re.search(r"\\usepackage\s*(?:\[[^\]]*\])?\s*\{[^}]*\bunicode-math\b", text)) or any(
        n == "mathbf" for n in macros
    )

    body0 = flat.body_start
    spans = math_spans(text, body0)
    floats = sorted(_ranges(text, FLOAT_ENVS, body0))
    titles = sorted(_group_ranges(text, TITLE_RE, body0))
    tabulars = sorted(_ranges(text, TABULAR_RE, body0))

    symbols: dict[str, Symbol] = {}
    styles: dict[str, Counter] = defaultdict(Counter)
    style_first: dict[tuple[str, str], int] = {}
    words: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(list))
    transposes: dict[str, list[int]] = defaultdict(list)
    greek_mathbf: dict[str, int] = {}
    macro_uses: dict[str, list[int]] = defaultdict(list)
    macro_re = re.compile(r"\\([A-Za-z@]+)")

    def sym(atom) -> Symbol:
        s = symbols.get(atom.key)
        if s is None:
            s = symbols[atom.key] = Symbol(atom.key, atom.parent, atom.base, atom.style)
        if atom.parent not in symbols:
            symbols[atom.parent] = Symbol(atom.parent, atom.parent, atom.base, atom.style)
        return s

    def add_def(target, offset: int, meaning: str | None, strong: bool, how: str) -> None:
        nonlocal_applied = applied_now if how not in ("table", "nomenclature", "glossary") else False
        key, form, written = target if isinstance(target, tuple) else (target, "", target)
        s = symbols.get(key)
        if s is None:
            return
        if meaning:
            meaning = meaning.strip(" ,.;:")
            if len(meaning) < 2 or not re.search(r"[A-Za-z]{2}", meaning):
                meaning = None
        s.defs.append(Definition(key, offset, meaning, strong, how, form if form != key else "", written, nonlocal_applied))

    applied_now = False
    infos: list[tuple[MathInfo, list]] = []
    for sp in spans:
        for name in macro_re.findall(sp.body):
            if name in macros:
                macro_uses[name].append(sp.start)
        body = expand(sp.body, macros) if "\\" in sp.body else sp.body
        info = parse_math(body)
        in_float = _inside(floats, sp.start)
        in_title = _inside(titles, sp.start)
        for at in info.atoms:
            if at.raw_style or at.style:
                key = (at.base, at.raw_style)
                styles[at.base][at.raw_style] += 1
                style_first.setdefault(key, sp.start)
        for w, fam in info.words:
            words[w][fam].append(sp.start)
        for tr in info.transposes:
            transposes[tr].append(sp.start)
        for g in info.greek_bold_mathbf:
            greek_mathbf.setdefault(g, sp.start)
        compound = _is_compound_term(text, sp, body)
        # In "f(x, n) := ..." the arguments are placeholders, local to this definition.
        args: set[str] = set()
        if info.first_rel in M_DEF_RELS or info.first_rel == "=" and _FUNC_APP.match(_strip_lead(_SCRIPTS.sub("", body))):
            lhs = [a for a in info.atoms if a.before_rel and not a.in_script]
            args = {a.key for a in lhs[1:]} if len(lhs) > 1 and _FUNC_APP.match(_strip_lead(_SCRIPTS.sub("", body))) else set()
        heads = []
        for at in info.atoms:
            s = sym(at)
            if at.in_script or at.key in info.bound or at.parent in info.bound or compound or at.key in args:
                continue
            s.uses.append(Use(sp.start, sp.end, sp.display, in_float, in_title, at.form if at.form != at.key else ""))
            if at.before_rel:
                heads.append(at)
        infos.append((info, heads, body))

    # Definitions from the prose around each span.
    prev_end = body0
    for k, sp in enumerate(spans):
        info, heads, xbody = infos[k]
        next_start = spans[k + 1].start if k + 1 < len(spans) else len(text)
        before_raw = text[max(prev_end, sp.start - 160) : sp.start]
        after_raw = text[sp.end : min(next_start, sp.end + 220)]
        prev_end = sp.end
        if in_any(titles, sp.start):
            continue
        targets = _targets(info, heads, xbody)
        applied_now = bool(_FUNC_APP.match(_strip_lead(_SCRIPTS.sub("", xbody))))
        if not targets:
            continue
        before = M.clean_prose(before_raw)
        after_clean = M.clean_prose(after_raw)
        # Math-internal definitions
        if info.first_rel in M_DEF_RELS:
            for key in targets:
                add_def(key, sp.start, None, True, ":=")
        elif info.first_rel is not None and sp.display:
            if info.first_rel == "=" and len(targets) == 1:
                strong = bool(re.search(r"\b(?:defined?|define|given|denote[sd]?)\s+(?:as|by)?\s*:?\s*$", before, re.I))
                add_def(targets[0], sp.start, None, strong, "equation")
        elif info.first_rel is not None and not sp.display:
            if info.first_rel in (
                "\\in",
                "\\sim",
                ":",
                "\\subset",
                "\\subseteq",
                "=",
                "\\coloneqq",
                "\\to",
                "\\colon",
                "\\gets",
                "\\leftarrow",
            ):
                for key in targets:
                    add_def(key, sp.start, None, False, info.first_rel)

        simple = info.first_rel is None
        n = len(targets)
        # "let $x$ be/denote ...", "let $x \in X$ be ..."
        if M.LET_BEFORE.search(before):
            m = M.DEFINE_AFTER.match(after_clean)
            if m is None and re.search(r"\bwrit(?:e|ing)\s*$", before, re.I):
                m = re.match(r"\s*for\s+(.*)", after_clean, re.S)  # "writing $z_\alpha$ for the upper quantile"
            meanings = _meanings(m.group(1) if m else None, n)
            for key, mean in zip(targets, meanings, strict=False):
                add_def(key, sp.start, mean, True, "let")
            continue
        m = M.DENOTE_BY_BEFORE.search(before)
        if m and simple:
            mean = M.noun_phrase(m.group(1))
            for key in targets:
                add_def(key, sp.start, mean if n == 1 else None, True, "denote")
            continue
        m = M.DENOTED_BEFORE.search(before)
        if m and simple:
            mean = M.trailing_noun_phrase(m.group(1), strict=True)
            for key in targets:
                add_def(key, sp.start, mean if n == 1 else None, True, "denoted")
            continue
        m = M.DEFINE_AFTER.match(after_clean)
        if m and (simple or info.first_rel in ("\\in", "\\sim", ":")) and M.is_subject(before):
            sentence = re.split(r"[.;!?]\s", M.clean_prose(text[max(body0, sp.start - 400) : sp.start]))[-1]
            if (
                re.match(r"\s*,?\s*(?:be|to be)\b", after_clean, re.I)
                and not M.WEAK_INTRO_BEFORE.search(before)
                and not re.search(r"\blet\b", sentence, re.I)  # "let $A$ be ... and $B$ be ..."
            ):
                pass  # "can $x$ be ..." is not a definition
            else:
                for key, mean in zip(targets, _meanings(m.group(1), n), strict=False):
                    add_def(key, sp.start, mean, True, "denotes")
                continue
        m = M.IS_AFTER.match(after_clean)
        if m and simple and M.CONTEXT_BEFORE.search(before):
            # "is the ..." names the symbol; "is a ..." usually states a property ("$X_i$ is a collider").
            strong = bool(re.match(r"\s*,?\s*(?:is|are|was|were)\s+(?:the|our)\b", after_clean, re.I)) and (
                bool(re.search(r"(?:\bwhere|\bwith|\bhere|\band|,)\s*,?\s*$", before, re.I)) or M.sentence_start(before)
            )
            for key, mean in zip(targets, _meanings(m.group(1), n), strict=False):
                add_def(key, sp.start, mean, strong, "where")
            continue
        if M.FORMULA_AFTER.match(after_clean):
            for key in targets:
                add_def(key, sp.start, None, True, "formula")
            continue
        if n == 1:
            m = M.APPOSITIVE_BEFORE.search(before)
            if m:
                mean = M.trailing_noun_phrase(before)
                if mean:
                    add_def(targets[0], sp.start, mean, False, "appositive")
                    continue
            m = M.APPOSITIVE_AFTER.match(after_clean)
            if m and re.search(r"\b(?:with|where)\s*$", before, re.I):
                add_def(targets[0], sp.start, M.noun_phrase(m.group(1)), True, "with")
                continue
            if m and re.match(r"\s*,\s*(?:the|an?|our)\s+[^,.;]{2,60},", after_clean):
                add_def(targets[0], sp.start, M.noun_phrase(m.group(1)), False, "appositive")  # "$\rho(B)$, the spectral radius,"
                continue
            if info.atoms and len(info.atoms) == 1 or len(xbody.strip()) <= 30:
                mean = M.count_noun_after(after_raw) if re.match(r"\s", after_raw[:1] or "x") else None
                if mean:
                    add_def(targets[0], sp.start, mean, False, "count")
                    continue
                mean = M.bare_noun_before(before)
                if mean:
                    add_def(targets[0], sp.start, mean, False, "noun")
                    continue
        if M.WEAK_INTRO_BEFORE.search(before):
            for key in targets:
                add_def(key, sp.start, None, False, "intro")

    _table_definitions(text, spans, infos, tabulars, add_def)
    _nomenclature(text, body0, macros, sym, add_def)

    for s in symbols.values():
        s.defs.sort(key=lambda d: d.offset)

    return NotationIndex(
        flat=flat,
        macros=macros,
        macro_conflicts=conflicts,
        symbols=symbols,
        styles=dict(styles),
        style_first=style_first,
        words={w: dict(f) for w, f in words.items()},
        transposes=dict(transposes),
        greek_mathbf=greek_mathbf,
        unicode_math=unicode_math,
        macro_uses_in_math=dict(macro_uses),
    )


M_DEF_RELS = {"\\coloneqq", "\\coloneq", "\\triangleq", "\\defeq", "\\eqdef", ":=", "\\stackrel", "\\doteq", "\\equiv"}


def in_any(ranges, pos) -> bool:
    return _inside(ranges, pos)


def _targets(info: MathInfo, heads, body_text: str) -> list[str]:
    """The keys an expression introduces: atoms before its first relation, not a function's arguments."""
    keys: list[tuple[str, str]] = []
    for at in heads:
        if any(k[:2] == (at.key, at.form) for k in keys):
            continue
        keys.append((at.key, at.form, at.written))
    if not keys:
        return []
    lhs = _LHS_SPLIT.split(body_text, 1)[0]
    core = _SCRIPTS.sub(" ", lhs)  # drop scripts
    core = re.sub(r"(?:\\left)?\((?:[^()]|\([^()]*\))*(?:\\right)?\)", " ", core)  # drop function arguments
    if _COMPLEX.search(core):
        return []  # "$\\frac{a}{b}$ is the rate", "$\\partial_i F$ denotes": an expression, not a symbol
    if not _LEAD_OK.match(body_text[: heads[0].offset]):
        return []  # "$\\exp(r(x))$ represents", "$[z_q, z_p]$ denotes": the symbol is not what is being defined
    # f(x), p(y | x), \mathcal{L}_{\mathrm{CE}}(\theta): only the function is introduced.
    if _FUNC_APP.match(_strip_lead(_SCRIPTS.sub("", body_text))):
        return keys[:1]
    if len(keys) > 4:
        return []
    # "x y" with no separator is a product, not a list.
    if len(keys) > 1 and not re.search(r",|\\in|\\sim|=", body_text):
        return keys[:1] if len(body_text.strip()) <= 3 else []
    return keys


_LAYOUT = {
    "smash",
    "displaystyle",
    "textstyle",
    "scriptstyle",
    "mathstrut",
    "small",
    "footnotesize",
    "scriptsize",
    "large",
    "notag",
    "nonumber",
    "boxed",
}
_SCRIPTS = re.compile(r"[_^]\s*(?:\{(?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*\}|\\[A-Za-z]+(?:\s*\{[^{}]*\})?|\S)")
_FUNC_APP = re.compile(r"\s*(?:\\[A-Za-z]+\s*\{[^{}]*\}|\\[A-Za-z]+|[A-Za-z])\s*'*\s*(?:\\left\s*)?[(\[]")


def _strip_lead(s: str) -> str:
    return re.sub(r"^\s*(?:\\begin\s*\{[A-Za-z*]+\}(?:\{[^{}]*\})?|\\(?:" + "|".join(_LAYOUT) + r")\b|[{&\s])*", "", s)


_LHS_SPLIT = re.compile(
    r"=|\\in\b|\\sim\b|\\coloneqq|\\triangleq|\\le|\\ge|<|>|:|\\to\b|\\equiv|\\approx|\\defeq|\\subset|\\mapsto"
)
_COMPLEX = re.compile(
    r"\\(?:frac|dfrac|tfrac|sum|prod|int|cdot|times|exp|log|sqrt|partial|nabla|min|max|sup|inf|lim|det|tr|Tr|odot|otimes|oplus|circ|mathbb\s*\{E\})\b|\+|/|\\\||\|"
    r"|(?<![_^{(\s])\s*-\s*(?![}\d])"
)
_LEAD_OK = re.compile(
    r"^(?:\s|\{|&|\\(?:"
    + "|".join(sorted(set(STYLES) | set(ACCENTS) | _LAYOUT, key=len, reverse=True))
    + r")\b\s*\{?|\\left\b|\\begin\s*\{[A-Za-z*]+\}(?:\{[^{}]*\})?)*$"
)


def _meanings(after: str | None, n: int) -> list[str | None]:
    if after is None:
        return [None] * n
    if n == 1:
        return [M.noun_phrase(after)]
    return M.split_meanings(after, n)


def _is_compound_term(text: str, sp, body: str) -> bool:
    """$k$-means, top-$k$, $n$-gram, the $i$-th, $\\ell_2$ norm, Recall@$K$: names, not uses of a symbol."""
    if sp.display:
        return False
    nxt = text[sp.end : sp.end + 1]
    prv = text[max(0, sp.start - 1) : sp.start]
    if nxt == "-" or prv in ("-", "@", "/"):
        return len(body.strip()) <= 30
    if re.fullmatch(
        r"\s*(?:\\ell|L|l|\\mathcal\{L\}|\\mathrm\{L\}|\\mathbf\{L\})\s*_\s*\{?\s*(?:\d|\\infty|p|q|\\infty)\s*\}?\s*(?:\^\s*\{?\s*\d\s*\}?)?\s*",
        body,
    ):
        return True
    if re.fullmatch(r"\s*R\s*\^\s*\{?\s*2\s*\}?\s*", body):
        return True  # R^2, the coefficient of determination
    if re.fullmatch(r"\s*[A-Za-z]\s*\^\s*\{?\s*\d\s*\}?\s*", body) and re.match(
        r"\s*(?:-?score|metric|value|statistic)", text[sp.end : sp.end + 12]
    ):
        return True
    return False


def _table_definitions(text, spans, infos, tabulars, add_def) -> None:
    """A notation table: rows like `$x$ & input features \\\\` define x."""
    if not tabulars:
        return
    import bisect

    starts = [s.start for s in spans]
    for a, b in tabulars:
        i = bisect.bisect_left(starts, a)
        rows_with_def = []
        while i < len(spans) and spans[i].start < b:
            sp = spans[i]
            info, heads, _ = infos[i]
            cut = max(text.rfind("\\\\", a, sp.start) + 2, a)
            lead = text[cut : sp.start]
            lead = re.sub(r"\\begin\s*\{[^}]*\}(?:\s*\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\})*", "", lead)
            lead = re.sub(r"\\(?:hline|midrule|toprule|bottomrule|cmidrule\{[^}]*\}|rowcolor\{[^}]*\}|addlinespace)", "", lead)
            after = text[sp.end : min(b, sp.end + 200)]
            # `$x$ & input \\` or `$x$ & $\triangleq$ & input \\` (a column for "=" or ":")
            after = re.sub(r"^\s*&\s*(?:\$\s*(?:\\triangleq|\\coloneqq|:=|=|:|\\equiv|\\doteq)\s*\$|:|=|--?)\s*(?=&)", "", after)
            m = re.match(r"\s*&\s*([^&\\]*(?:\\(?!\\)[^&\\]*)*?)\s*(?:&|\\\\|\\end)", after, re.S)
            if m and not lead.strip(" \n{}") and info.first_rel is None and len(heads) == 1:
                desc = M.clean_prose(m.group(1)).strip()
                if desc and re.search(r"[A-Za-z]{3}", desc) and "$" not in m.group(1)[:1]:
                    rows_with_def.append(((heads[0].key, heads[0].form, heads[0].written), sp.start, desc))
            i += 1
        if len(rows_with_def) >= 3:  # one stray row is a results table, three are a notation table
            for key, off, desc in rows_with_def:
                add_def(key, off, desc[:80], True, "table")


def _nomenclature(text, body0, macros, sym, add_def) -> None:
    for m in NOMENCLATURE_RE.finditer(text):
        g1 = read_group(text, m.end() - 1)
        if not g1:
            continue
        g2 = read_group(text, g1[1])
        sym_src = g1[0].strip().strip("$")
        info = parse_math(expand(sym_src, macros))
        heads = [a for a in info.atoms if not a.in_script]
        if len(heads) != 1:
            continue
        s = sym(heads[0])
        del s
        add_def(
            (heads[0].key, heads[0].form, heads[0].written),
            m.start(),
            M.clean_prose(g2[0]).strip()[:80] if g2 else None,
            True,
            "nomenclature",
        )
    for m in GLOSSARY_RE.finditer(text):
        g = read_group(text, m.end() - 1)
        if not g:
            continue
        fields = g[0]
        nm = re.search(r"\b(?:symbol|name)\s*=\s*\{\s*\$([^$]+)\$\s*\}", fields)
        ds = re.search(r"\bdescription\s*=\s*\{([^{}]*)\}", fields)
        if not nm:
            continue
        info = parse_math(expand(nm.group(1), macros))
        heads = [a for a in info.atoms if not a.in_script]
        if len(heads) != 1:
            continue
        sym(heads[0])
        add_def(
            (heads[0].key, heads[0].form, heads[0].written),
            m.start(),
            M.clean_prose(ds.group(1)).strip() if ds else None,
            True,
            "glossary",
        )


def is_standard(key: str, parent: str) -> bool:
    return key in STANDARD or parent in STANDARD or key in EXPECTATIONS


def document_root(doc: Document) -> Path:
    return doc.path if doc.path.is_dir() else doc.path.parent
