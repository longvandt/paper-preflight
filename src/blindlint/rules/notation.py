"""Math notation consistency (NOT001-NOT008).

Works on LaTeX sources, where math structure survives. For PDFs, only the two meaning checks run, from
"let x denote ..." sentences in the extracted text (see `blindlint.notation.pdf`).
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from ..model import Document, Finding, Location, Severity
from ..notation import meaning as M
from ..notation.analyze import NotationIndex, Symbol, get_index, is_standard
from ..notation.symbols import BOLD_FAMILY, LOWER_GREEK, WORD_FAMILY
from ..registry import Context, rule

MODULE = "notation"
VARIANTS = [("\\epsilon", "\\varepsilon"), ("\\phi", "\\varphi"), ("\\theta", "\\vartheta"), ("\\rho", "\\varrho"),
            ("\\sigma", "\\varsigma"), ("\\pi", "\\varpi"), ("\\kappa", "\\varkappa")]  # fmt: skip


def _f(idx: NotationIndex, rid: str, sev: str, msg: str, offset: int, hint: str | None = None) -> Finding:
    return Finding(rid, Severity(sev), msg, idx.locate(offset), idx.snippet(offset), hint)


def _where(idx: NotationIndex, offset: int) -> str:
    loc = idx.locate(offset)
    return f"{loc.file}:{loc.line}"


def _show(key: str) -> str:
    return f"${key}$"


def _symbols(idx: NotationIndex) -> Iterator[Symbol]:
    return iter(idx.symbols.values())


# --------------------------------------------------------------------------- NOT001 / NOT002


FAR = 60_000  # characters, about 15 pages
_CLEAR_DEFS = {"let", "denote", "denoted", "denotes", "where", "with", "table", "nomenclature", "glossary"}


def _too_late(idx: NotationIndex, use_end: int, def_offset: int) -> bool:
    """A definition right after the equation ("..., where $x$ is ...") is on time; one in a later paragraph is not."""
    text = idx.flat.text
    gap = def_offset - use_end
    if gap <= 800:
        return False
    m = re.compile(r"\n[ \t]*\n").search(text, use_end)
    par_end = m.start() if m else len(text)
    return def_offset > min(par_end, use_end + 3000)


@rule(
    "NOT001",
    "Symbol used before it is defined",
    MODULE,
    "warning",
    'A math symbol appears in a paragraph before the one that defines it ("let $x$ denote...", "where $x$ is...").',
    kinds=("tex",),
)
def used_before_defined(doc: Document, ctx: Context) -> Iterator[Finding]:
    idx = get_index(doc)
    for s in _symbols(idx):
        if not s.uses or _skip(s):
            continue
        all_defs = idx.related_defs(s.key)
        hit = None
        for u in s.uses:
            if u.in_float or u.in_title:
                continue
            # A definition of p_0 says nothing about p_\theta; a definition of x covers x_i and x_0.
            rel = [d for d in all_defs if d.form in ("", u.form)]
            # A notation table at the end is a reference, not where the reader meets the symbol: it can show that a
            # symbol is defined, but it is not the definition a reader needed earlier.
            if not rel or not any(d.strong and d.how not in ("table", "nomenclature", "glossary") for d in rel):
                continue
            d = min(rel, key=lambda d: d.offset)
            if d.offset - u.offset > FAR and idx.locate(d.offset).file != idx.locate(u.offset).file:
                continue  # another chapter of a thesis, tens of pages on: a different use of the letter, not a late definition
            if d.offset > u.offset and _too_late(idx, u.span_end, d.offset):
                hit = (u, d)
                break
        if hit is None:
            continue
        u, d = hit
        yield _f(
            idx,
            "NOT001",
            "warning",
            f"{_show(s.key)} is used here but defined later, at {_where(idx, d.offset)}"
            + (f' ("{d.meaning}")' if d.meaning and d.strong and d.how in _CLEAR_DEFS else ""),
            u.offset,
            "Move the definition up, or define the symbol where it first appears.",
        )


@rule(
    "NOT002",
    "Symbols never defined",
    MODULE,
    "info",
    "Math symbols that are used but never introduced in the text, listed in one note per document. Standard symbols "
    "(\\mathbb{R}, \\mathbb{E}, O(·)) and upright labels (\\mathrm{s}) are skipped.",
    kinds=("tex",),
)
def never_defined(doc: Document, ctx: Context) -> Iterator[Finding]:
    idx = get_index(doc)
    missing = []
    for s in _symbols(idx):
        if not s.uses or _skip(s) or idx.is_defined(s.key):
            continue
        if s.key != s.parent and s.parent in idx.symbols and idx.symbols[s.parent].uses and not idx.is_defined(s.parent):
            continue  # report \hat{x} under x
        missing.append(s)
    if not missing:
        return
    missing.sort(key=lambda s: (-len(s.uses), s.uses[0].offset))
    shown = ", ".join(f"{_show(s.key)} ({len(s.uses)}×, first at {_where(idx, s.uses[0].offset)})" for s in missing[:12])
    more = f", and {len(missing) - 12} more" if len(missing) > 12 else ""
    first = min(missing, key=lambda s: s.uses[0].offset)
    yield _f(
        idx,
        "NOT002",
        "info",
        f"{len(missing)} symbol{'s are' if len(missing) > 1 else ' is'} used but never defined: {shown}{more}",
        first.uses[0].offset,
        'Say what each one is the first time it appears ("where $x$ denotes ..."), or run `blindlint notation --all` '
        "to see them in a table.",
    )


def _skip(s: Symbol) -> bool:
    """Standard symbols, and upright single letters, which are labels by convention (\\mathrm{s}, \\mathsf{a})."""
    return is_standard(s.key, s.parent) or s.style in ("mathrm", "mathsf", "mathtt") or s.key in ("i", "j")


# --------------------------------------------------------------------------- NOT003 / NOT004


@rule(
    "NOT003",
    "One symbol, two meanings",
    MODULE,
    "warning",
    'The same symbol is defined twice with meanings that share no words ("$d$ denotes the dimension" / "$d$ denotes the distance").',
)
def two_meanings(doc: Document, ctx: Context) -> Iterator[Finding]:
    if doc.kind == "pdf":
        from ..notation.pdf import pdf_index

        yield from _two_meanings_pdf(doc, pdf_index(doc))
        return
    idx = get_index(doc)
    for s in _symbols(idx):
        if s.key in ("i", "j", "k"):
            continue  # loop indices are reused on purpose
        by_form: dict[str, list] = {}
        for d in s.strong_defs:
            if d.meaning and not d.applied:
                # Compare only identical notation: x_i and x_j, or D and D^{fea}, are often different things.
                by_form.setdefault(re.sub(r"\s+", "", d.written), []).append(d)
        pair = next((p for p in map(_first_clash, by_form.values()) if p), None)
        if pair:
            a, b = pair
            yield _f(
                idx,
                "NOT003",
                "warning",
                f'{_show(s.key)} means "{a.meaning}" at {_where(idx, a.offset)} and "{b.meaning}" here',
                b.offset,
                "Use a different symbol for one of them, or say explicitly that the symbol is reused.",
            )


def _first_clash(defs):
    for i, a in enumerate(defs):
        for b in defs[i + 1 :]:
            if M.clearly_different(a.meaning, b.meaning):
                return a, b
    return None


@rule(
    "NOT004",
    "One meaning, two symbols",
    MODULE,
    "warning",
    'Two different symbols are defined with the same meaning ("$\\eta$ is the learning rate" / "$\\alpha$ is the learning rate").',
)
def two_symbols(doc: Document, ctx: Context) -> Iterator[Finding]:
    if doc.kind == "pdf":
        from ..notation.pdf import pdf_index

        yield from _two_symbols_pdf(doc, pdf_index(doc))
        return
    idx = get_index(doc)
    by_meaning: dict[tuple[str, ...], list] = {}
    for s in _symbols(idx):
        seen = set()
        for d in s.strong_defs:
            if not d.meaning:
                continue
            norm = M.normalize(d.meaning)
            if not _specific(norm) or norm in seen:
                continue
            seen.add(norm)
            by_meaning.setdefault(norm, []).append((s, d))
    for items in by_meaning.values():
        keys = []
        for s, d in items:
            if s.key in [k.key for k, _ in keys] or any(_related(s, k) for k, _ in keys):
                continue
            keys.append((s, d))
        if len(keys) < 2:
            continue
        (s1, d1), (s2, d2) = sorted(keys, key=lambda x: x[1].offset)[:2]
        yield _f(
            idx,
            "NOT004",
            "warning",
            f'"{d2.meaning}" is written {_show(s2.key)} here but {_show(s1.key)} at {_where(idx, d1.offset)}',
            d2.offset,
            "Pick one symbol for this quantity and use it throughout.",
        )


def _specific(norm: tuple[str, ...]) -> bool:
    """Specific enough that two symbols for it are a real inconsistency: "learning rate", "temperature"."""
    cont = M.content(" ".join(norm))
    return len(cont) >= 2 or (len(cont) == 1 and len(next(iter(cont))) >= 8)


def _related(a: Symbol, b: Symbol) -> bool:
    """x and \\hat{x}, x and x^*, L and L_{\\text{CE}}: variants of one symbol, not two symbols."""
    return a.parent == b.parent or a.base == b.base and a.style == b.style


# --------------------------------------------------------------------------- NOT005 - NOT008


@rule(
    "NOT005",
    "Same symbol, different styles",
    MODULE,
    "warning",
    "One letter is set in two bold styles (\\mathbf{x} upright vs \\bm{x} italic), or one operator name in two fonts "
    "(\\mathrm{softmax} vs plain italic softmax).",
    kinds=("tex",),
)
def mixed_styles(doc: Document, ctx: Context) -> Iterator[Finding]:
    idx = get_index(doc)
    for base, counts in idx.styles.items():
        if base.startswith("\\") and base[1:] in LOWER_GREEK:
            continue  # \mathbf does nothing to these; NOT008 reports it
        fams: dict[str, int] = {}
        raw_for: dict[str, list[str]] = {}
        for raw, n in counts.items():
            from ..notation.symbols import STYLES

            fam = STYLES.get(raw, raw)
            if fam in BOLD_FAMILY:
                fams[fam] = fams.get(fam, 0) + n
                raw_for.setdefault(fam, []).append(raw)
        if len(fams) < 2:
            continue
        minority = min(fams, key=lambda f: fams[f])
        major = max(fams, key=lambda f: fams[f])
        off = min(idx.style_first[(base, r)] for r in raw_for[minority])
        yield _f(
            idx,
            "NOT005",
            "warning",
            f"{base.lstrip(chr(92))} is set as \\{raw_for[major][0]}{{{base}}} ({fams[major]}×) and as "
            f"\\{raw_for[minority][0]}{{{base}}} ({fams[minority]}×); they print differently "
            f"({BOLD_FAMILY[major]} vs {BOLD_FAMILY[minority]})",
            off,
            "Define one macro per symbol (e.g. \\newcommand{\\vx}{\\bm{x}}) and use it everywhere.",
        )
    for word, fams in idx.words.items():
        groups: dict[str, list[tuple[str, int]]] = {}
        for fam, offs in fams.items():
            groups.setdefault(WORD_FAMILY.get(fam, fam), []).extend((fam, o) for o in offs)
        if len(groups) < 2 or len(word) < 2:
            continue
        if "italic" in groups and len(word) < 3:
            continue
        ranked = sorted(groups.items(), key=lambda kv: -len(kv[1]))
        major, minor = ranked[0], ranked[1]
        if word.lower() in _COMMON_WORDS:
            continue
        cmd = lambda f, w=word: f"plain {w}" if f == "italic" else f"{f}{{{w}}}"  # noqa: E731
        yield _f(
            idx,
            "NOT005",
            "warning",
            f'"{word}" is written as {cmd(major[1][0][0])} ({len(major[1])}×) and as {cmd(minor[1][0][0])} '
            f"({len(minor[1])}×) in math; they print in different fonts ({major[0]} vs {minor[0]})",
            min(o for _, o in minor[1]),
            f"Declare it once, e.g. \\DeclareMathOperator{{\\{re.sub('[^A-Za-z]', '', word)}}}{{{word}}}, and use that.",
        )


_COMMON_WORDS = {"if", "and", "for", "else", "otherwise", "where", "with", "all", "the", "s.t", "st", "subject", "to",
                 "such", "that", "is", "of", "in", "on", "or", "not", "then"}  # fmt: skip


@rule(
    "NOT006",
    "Mixed notation conventions",
    MODULE,
    "warning",
    "The transpose is written two ways (^\\top and ^T), or both variants of a Greek letter are used "
    "(\\epsilon and \\varepsilon) without being defined as different things.",
    kinds=("tex",),
)
def mixed_conventions(doc: Document, ctx: Context) -> Iterator[Finding]:
    idx = get_index(doc)
    if len(idx.transposes) >= 2:
        ranked = sorted(idx.transposes.items(), key=lambda kv: -len(kv[1]))
        (f1, o1), (f2, o2) = ranked[0], ranked[1]
        yield _f(
            idx,
            "NOT006",
            "warning",
            f"Transpose is written {f2} here ({len(o2)}×) but {f1} elsewhere ({len(o1)}×)",
            o2[0],
            "Pick one, ideally through a macro such as \\newcommand{\\T}{\\top}.",
        )
    for a, b in VARIANTS:
        sa = [s for s in idx.symbols.values() if s.base == a and s.uses]
        sb = [s for s in idx.symbols.values() if s.base == b and s.uses]
        if not sa or not sb:
            continue
        ma = {d.meaning for s in sa for d in s.defs if d.meaning}
        mb = {d.meaning for s in sb for d in s.defs if d.meaning}
        if ma and mb:
            continue  # both defined: probably two different things on purpose
        na, nb = sum(len(s.uses) for s in sa), sum(len(s.uses) for s in sb)
        minority = sa if na <= nb else sb
        first = min(u.offset for s in minority for u in s.uses)
        yield _f(
            idx,
            "NOT006",
            "info",
            f"Both {a} ({na}×) and {b} ({nb}×) are used; if they are the same quantity, pick one glyph",
            first,
        )


@rule(
    "NOT007",
    "Notation macro defined twice",
    MODULE,
    "warning",
    "A macro used in math is defined more than once with different bodies, e.g. in two chapters merged into a thesis; "
    "with \\providecommand the second one is silently ignored.",
    kinds=("tex",),
)
def macro_conflicts(doc: Document, ctx: Context) -> Iterator[Finding]:
    idx = get_index(doc)
    for defs in idx.macro_conflicts:
        name = defs[0].name
        if "@" in name or not idx.macro_uses_in_math.get(name):
            continue
        bodies = []
        for d in defs:
            b = re.sub(r"[\s{}]", "", d.body)
            if b not in [x for x, _ in bodies]:
                bodies.append((b, d))
        if len(bodies) < 2:
            continue
        first, second = bodies[0][1], bodies[1][1]
        body_start = idx.flat.body_start
        # A \renewcommand in the preamble that overrides a template's macro file is deliberate. What goes wrong is
        # a definition that changes in the middle of the document (chapters with their own macros), or a
        # \providecommand that LaTeX silently skips.
        uses = idx.macro_uses_in_math.get(name, [])
        changes_mid_document = second.offset >= body_start > 0 and any(max(first.offset, 0) < u < second.offset for u in uses)
        silently_ignored = second.how == "providecommand"
        if not (changes_mid_document or silently_ignored):
            continue
        where_first = _where(idx, first.offset) if first.offset >= 0 else "a local .sty file"
        off = second.offset if second.offset >= 0 else 0
        effective = idx.macros.get(name)
        yield Finding(
            "NOT007",
            Severity.WARNING,
            f"\\{name} is defined as {{{first.body.strip()}}} at {where_first} and again as {{{second.body.strip()}}}"
            + (f"; LaTeX uses {{{effective.body.strip()}}}" if effective else ""),
            idx.locate(off) if second.offset >= 0 else Location(doc.name, where="local .sty"),
            idx.snippet(off) if second.offset >= 0 else None,
            "Keep one definition in a shared macros file and \\input it once.",
        )


@rule(
    "NOT008",
    "\\mathbf on a lowercase Greek letter",
    MODULE,
    "warning",
    "\\mathbf{\\theta} prints a normal θ in standard LaTeX. Use \\bm{\\theta} or \\boldsymbol{\\theta}.",
    kinds=("tex",),
)
def mathbf_greek(doc: Document, ctx: Context) -> Iterator[Finding]:
    idx = get_index(doc)
    if idx.unicode_math:
        return
    for g, off in idx.greek_mathbf.items():
        yield _f(
            idx,
            "NOT008",
            "warning",
            f"\\mathbf{{{g}}} is not bold: \\mathbf has no effect on lowercase Greek letters",
            off,
            f"Use \\bm{{{g}}} (package bm) or \\boldsymbol{{{g}}}.",
        )


# --------------------------------------------------------------------------- PDF (best effort)


def _two_meanings_pdf(doc, pidx) -> Iterator[Finding]:
    for key, defs in pidx.items():
        pair = _first_clash(defs)
        if pair:
            a, b = pair
            yield Finding(
                "NOT003",
                Severity.WARNING,
                f'{key} means "{a.meaning}" on page {a.page} and "{b.meaning}" here',
                Location(doc.name, page=b.page),
                b.snippet,
                "Use a different symbol for one of them. (From PDF text, best effort; the LaTeX source gives better results.)",
            )


def _two_symbols_pdf(doc, pidx) -> Iterator[Finding]:
    by_meaning: dict[tuple[str, ...], list] = {}
    for key, defs in pidx.items():
        for d in defs:
            norm = M.normalize(d.meaning)
            if _specific(norm):
                by_meaning.setdefault(norm, [])
                if key not in [k for k, _ in by_meaning[norm]]:
                    by_meaning[norm].append((key, d))
    for _norm, items in by_meaning.items():
        if len(items) < 2:
            continue
        (k1, d1), (k2, d2) = sorted(items, key=lambda x: (x[1].page, x[1].pos))[:2]
        yield Finding(
            "NOT004",
            Severity.WARNING,
            f'"{d2.meaning}" is written {k2} here but {k1} on page {d1.page}',
            Location(doc.name, page=d2.page),
            d2.snippet,
            "Pick one symbol for this quantity. (From PDF text, best effort.)",
        )
