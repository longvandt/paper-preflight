"""Numbers with provenance (NUM001-NUM008).

Two modes:

- Traced: mark numbers in LaTeX with `\\pfnum{key}{93.4}` and point at result files (`\\pfresults{...}`,
  `--results`, or `[numbers] results` in blindlint.toml). Each printed value is compared with the result at the
  printed precision.
- Consistency (no setup, also on PDFs): the same `\\pfnum` key printed two ways, a number in the abstract that the
  body only has in a slightly different form, and table columns that mix decimal places.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from ..model import Chunk, Document, Finding, Location, Severity
from ..numbers.latex import (
    ABSTRACT_RE,
    LATEX_SNIPPET,
    NUM_TOKEN_RE,
    PfNum,
    PfResults,
    cell_numbers,
    find_pfnums,
    find_pfresults,
    find_tables,
    pure_cell_value,
    replace_pfnums,
)
from ..numbers.results import Registry, ResultSpec, load_registry
from ..numbers.values import Printed, compare, consistent, fmt, fmt_exact, parse_printed
from ..registry import Context, rule
from . import snippet

MODULE = "numbers"


# ----------------------------------------------------------------------------------------- shared analysis


@dataclass
class Analysis:
    chunks: dict[str, Chunk]
    pfnums: list[PfNum] = field(default_factory=list)
    pfresults: list[PfResults] = field(default_factory=list)
    registry: Registry | None = None
    missing: list[tuple[PfResults, str]] = field(default_factory=list)


_cache: dict[int, tuple[Document, int, Analysis]] = {}


def analyse(doc: Document, ctx: Context) -> Analysis:
    key = id(doc)
    hit = _cache.get(key)
    if hit and hit[0] is doc and hit[1] == id(ctx):
        return hit[2]
    a = _analyse(doc, ctx)
    _cache.clear()  # keep only the document being checked
    _cache[key] = (doc, id(ctx), a)
    return a


def _tex_root(doc: Document) -> Path:
    return doc.path if doc.path.is_dir() else doc.path.parent


def _analyse(doc: Document, ctx: Context) -> Analysis:
    chunks = {c.file: c for c in doc.chunks(include_meta=False)} if doc.kind == "tex" else {}
    a = Analysis(chunks)
    if doc.kind != "tex":
        return a
    for rel, src in doc.tex_files.items():
        a.pfnums += find_pfnums(rel, src)
        a.pfresults += find_pfresults(rel, src)
    settings = ctx.numbers
    specs = list(settings.results)
    known_names = {s.name or s.path.name for s in specs}
    root = _tex_root(doc)
    for pr in a.pfresults:
        cand = (root / pr.path) if not Path(pr.path).is_absolute() else Path(pr.path)
        if cand.exists():
            line = chunks[pr.file].locate(pr.offset).line
            specs.append(ResultSpec(cand, pr.prefix, name=pr.path, origin=f"{pr.file} line {line}"))
        elif Path(pr.path).name not in known_names:  # web uploads are matched by file name
            a.missing.append((pr, f"result file not found: {pr.path}"))
    if specs or a.pfnums:
        a.registry = load_registry(specs)
    return a


def _loc(a: Analysis, file: str, offset: int) -> Location:
    ch = a.chunks.get(file)
    return ch.locate(offset) if ch else Location(file)


def _snip(a: Analysis, file: str, start: int, end: int) -> str | None:
    ch = a.chunks.get(file)
    return snippet(ch.text, start, end) if ch else None


def _finding(a, rule_id, severity, message, file, start, end, hint=None) -> Finding:
    return Finding(rule_id, Severity(severity), message, _loc(a, file, start), _snip(a, file, start, end), hint)


# ---------------------------------------------------------------------------------- traced numbers


@rule(
    "NUM001",
    "number-mismatch",
    MODULE,
    "error",
    "A \\pfnum value does not match its result at the printed precision",
    kinds=("tex",),
)
def number_mismatch(doc: Document, ctx: Context):
    a = analyse(doc, ctx)
    if a.registry is None:
        return
    for n in a.pfnums:
        if n.error or n.printed is None:
            continue
        entry, _ = a.registry.lookup(n.key)
        if entry is None:
            continue
        tol = n.tol if n.tol is not None else ctx.numbers.tolerance
        v = compare(n.printed, entry.value, n.scale, tol)
        if v.ok or v.kind != "mismatch":
            continue
        scaled = f" × {fmt_exact(n.scale)} = {fmt_exact(v.expected)}" if n.scale != 1 else ""
        hint = f"Update the paper to {fmt(v.rounded)}, or rerun the experiment if the result file is out of date."
        if v.hint_scale == 100:
            hint = f"The value matches after multiplying by 100. If the file stores a fraction, write \\pfnum[scale=100]{{{n.key}}}{{…}}."
        elif v.hint_scale == -100:
            hint = "The value matches after dividing by 100. Check the scale= option."
        yield _finding(
            a,
            "NUM001",
            "error",
            f"{n.key}: the paper says {n.printed}, but {entry.file} has {fmt(entry.value)}{scaled}"
            + ("" if v.hint_scale else f", which rounds to {fmt(v.rounded)}"),
            n.file,
            n.offset,
            n.end,
            hint,
        )


@rule(
    "NUM002",
    "unknown-number-key",
    MODULE,
    "error",
    "A \\pfnum key that no result file defines, or that several files define",
    kinds=("tex",),
)
def unknown_key(doc: Document, ctx: Context):
    a = analyse(doc, ctx)
    if a.registry is None or not len(a.registry):
        return
    for n in a.pfnums:
        if n.error:
            continue
        entry, candidates = a.registry.lookup(n.key)
        if entry is not None:
            continue
        if candidates:
            keys = ", ".join(sorted(e.key for e in candidates)[:4])
            yield _finding(
                a,
                "NUM002",
                "error",
                f"{n.key} is ambiguous: it matches {keys}",
                n.file,
                n.offset,
                n.end,
                "Use the full key with its file prefix.",
            )
            continue
        close = a.registry.suggest(n.key)
        hint = f"Did you mean {' or '.join(close)}?" if close else "Run `blindlint numbers keys <files>` to list the keys."
        yield _finding(
            a,
            "NUM002",
            "error",
            f"{n.key} is not in the result files ({', '.join(a.registry.files[:3])}{'…' if len(a.registry.files) > 3 else ''})",
            n.file,
            n.offset,
            n.end,
            hint,
        )


@rule(
    "NUM003",
    "number-rounding",
    MODULE,
    "warning",
    "A \\pfnum value that was truncated or rounded twice instead of rounded once",
    kinds=("tex",),
)
def rounding(doc: Document, ctx: Context):
    a = analyse(doc, ctx)
    if a.registry is None:
        return
    for n in a.pfnums:
        if n.error or n.printed is None:
            continue
        entry, _ = a.registry.lookup(n.key)
        if entry is None:
            continue
        tol = n.tol if n.tol is not None else ctx.numbers.tolerance
        v = compare(n.printed, entry.value, n.scale, tol)
        if v.kind == "truncated":
            msg = f"{n.key}: {n.printed} cuts off {fmt_exact(v.expected)} instead of rounding it to {fmt(v.rounded)}"
        elif v.kind == "double-rounded":
            msg = f"{n.key}: {n.printed} was rounded twice; {fmt_exact(v.expected)} rounds to {fmt(v.rounded)}"
        else:
            continue
        yield _finding(a, "NUM003", "warning", msg, n.file, n.offset, n.end, f"Print {fmt(v.rounded)}.")


@rule(
    "NUM004",
    "number-printed-twice",
    MODULE,
    "warning",
    "One \\pfnum key printed with values that cannot both be roundings of the same result",
    kinds=("tex",),
)
def same_key_differs(doc: Document, ctx: Context):
    a = analyse(doc, ctx)
    first: dict[str, PfNum] = {}
    for n in a.pfnums:
        if n.error or n.printed is None:
            continue
        ref = first.setdefault(n.key, n)
        if ref is n or consistent(ref.printed, n.printed, ref.scale, n.scale):
            continue
        where = _loc(a, ref.file, ref.offset)
        yield _finding(
            a,
            "NUM004",
            "warning",
            f"{n.key} is printed as {n.printed} here but as {ref.printed} at {ref.file} {where}",
            n.file,
            n.offset,
            n.end,
            "One of them is stale. Update both from the result file.",
        )


@rule(
    "NUM008",
    "result-files",
    MODULE,
    "error",
    "A result file that cannot be found or read, a malformed \\pfnum, or \\pfnum values with no result files to check",
    kinds=("tex",),
)
def result_problems(doc: Document, ctx: Context):
    a = analyse(doc, ctx)
    for pr, msg in a.missing:
        yield _finding(
            a,
            "NUM008",
            "error",
            msg,
            pr.file,
            pr.offset,
            pr.offset + 10,
            "Fix the path in \\pfresults; it is relative to the main .tex folder.",
        )
    if a.registry is not None:
        for p in a.registry.problems:
            yield Finding(
                "NUM008",
                Severity.ERROR,
                p.message,
                Location(p.spec.origin or p.spec.display),
                None,
                "Check the path given with --results, [numbers] results or \\pfresults.",
            )
    for n in a.pfnums:
        if n.error:
            yield _finding(
                a,
                "NUM008",
                "error",
                n.error,
                n.file,
                n.offset,
                n.end,
                "Write \\pfnum[scale=100]{key}{93.4}: options, key, then one number.",
            )
    usable = [n for n in a.pfnums if not n.error]
    if (
        usable
        and (a.registry is None or not len(a.registry))
        and not a.missing
        and not (a.registry is not None and a.registry.problems)
    ):
        n = usable[0]
        yield Finding(
            "NUM008",
            Severity.WARNING,
            f"{len(usable)} \\pfnum value(s) but no result files to check them against",
            _loc(a, n.file, n.offset),
            _snip(a, n.file, n.offset, n.end),
            "Add \\pfresults{results.json} to the paper, pass --results, or set [numbers] results in blindlint.toml.",
        )


@rule(
    "NUM005",
    "untraced-table-numbers",
    MODULE,
    "warning",
    "Decimal numbers in tables that are not wrapped in \\pfnum (when the paper uses \\pfnum, or require_tables is on)",
    kinds=("tex",),
)
def untraced_tables(doc: Document, ctx: Context):
    a = analyse(doc, ctx)
    if not (a.pfnums or ctx.numbers.require_tables):
        return
    for rel, src in doc.tex_files.items():
        masked = replace_pfnums(src, placeholder="\x00")
        for t in find_tables(rel, masked):
            untraced = []
            for cell in t.cells:
                for off, tok in cell_numbers(cell.text):
                    if "." in tok or "%" in tok:
                        untraced.append((cell.offset + off, tok))
            if not untraced:
                continue
            off, _ = untraced[0]
            examples = ", ".join(tok.strip() for _, tok in untraced[:4]) + ("…" if len(untraced) > 4 else "")
            yield Finding(
                "NUM005",
                Severity.WARNING,
                f"Table has {len(untraced)} number(s) not traced to a result file: {examples}",
                _loc(a, rel, off),
                _snip(a, rel, off, off + len(untraced[0][1])),
                "Wrap each value as \\pfnum{key}{value} so blindlint can check it, or ignore NUM005 for tables of "
                "numbers from other papers.",
            )


# ------------------------------------------------------------------------------------ consistency


@rule(
    "NUM006",
    "abstract-number-mismatch",
    MODULE,
    "warning",
    "A number in the abstract that the rest of the paper only reports in a slightly different form",
)
def abstract_vs_body(doc: Document, ctx: Context):
    parts = _abstract_and_body(doc)
    if parts is None:
        return
    abstract, body, locate = parts
    body_nums = [p for p in (parse_printed(m.group(0)) for m in NUM_TOKEN_RE.finditer(body)) if p is not None]
    if not body_nums:
        return
    for m in NUM_TOKEN_RE.finditer(abstract):
        tok = m.group(0)
        p = parse_printed(tok)
        if p is None or not _is_claim(abstract, m, p):
            continue
        scalings = [(Decimal(1), Decimal(1)), (Decimal(100), Decimal(1)), (Decimal(1), Decimal(100))]
        # Only body numbers printed at least as precisely as the abstract number can confirm or contradict it
        # ("1" in "1 Introduction" says nothing about 76.4).
        pairs = [(b, sa, sb) for b in body_nums for sa, sb in scalings if b.quantum / sb <= p.quantum / sa]
        if any(consistent(p, b, sa, sb) for b, sa, sb in pairs):
            continue
        best = None
        for b, sa, sb in pairs:
            diff = abs(p.value / sa - b.value / sb)
            if diff <= 3 * p.quantum / sa and (best is None or diff < best[0]):
                best = (diff, b, sa, sb)
        if best is None:
            continue
        _, b, sa, sb = best
        rounded = (b.value / sb * sa).quantize(p.quantum)
        loc, snip = locate(m.start(), m.end())
        yield Finding(
            "NUM006",
            Severity.WARNING,
            f"The abstract says {p}, but the paper reports {b} (which rounds to {fmt(rounded)}) and never {p}",
            loc,
            snip,
            "One of them is stale or mistyped. If the abstract number comes from elsewhere, add NUM006 to ignore.",
        )


_DERIVED_BEFORE_RE = re.compile(
    r"(?:\bby|\bup\s+to|\bover|\bthan|\babout|\bnearly|\balmost|\bapprox\w*|\baround|[~≈+±]|\\pm|\\approx|\$\\sim\$?)\s*\$?\s*$",
    re.I,
)
_DERIVED_AFTER_RE = re.compile(
    r"^\s*\$?\s*(?:x\b|×|\\times|times\b|fold\b|-fold|\\%?\s*(?:fewer|less|more|faster|slower|smaller|larger|reduction|improvement|increase|decrease|gain|speed))",
    re.I,
)


def _is_claim(text: str, m: re.Match, p: Printed) -> bool:
    """A result number worth tracing: has decimals, three significant digits, and is not a relative change."""
    tok = m.group(0)
    if "." not in tok:
        return False
    digits = re.sub(r"\D", "", tok).lstrip("0")
    if len(digits) < 3:
        return False
    if _DERIVED_BEFORE_RE.search(text[max(0, m.start() - 16) : m.start()]):
        return False
    if _DERIVED_AFTER_RE.match(text[m.end() : m.end() + 24]):
        return False
    return True


def _abstract_and_body(doc: Document):
    if doc.kind == "tex":
        chunks = {c.file: c for c in doc.chunks(include_meta=False)}
        for rel, src in doc.tex_files.items():
            m = ABSTRACT_RE.search(src)
            if not m:
                continue
            ab_start = m.start(1)
            abstract = replace_pfnums_keep(src, m.start(1), m.end(1))
            body = "\n".join(replace_pfnums(s if r != rel else s[: m.start()] + s[m.end() :]) for r, s in doc.tex_files.items())
            ch = chunks[rel]

            def locate(s, e, ab_start=ab_start, ch=ch, abstract=abstract):
                return ch.locate(ab_start + s), snippet(abstract, s, e)

            return abstract, body, locate
        return None
    pages = [Chunk(t, doc.name, page=i) for i, t in enumerate((c.text for c in doc.chunks(include_meta=False)), start=1)]
    for ch in pages[:2]:
        m = re.search(r"\bA\s?BSTRACT\b|\bAbstract\b", ch.text)
        if not m:
            continue
        end = re.search(
            r"\b(?:1|I)\.?\s+I\s?NTRODUCTION\b|\b(?:1|I)\.?\s+Introduction\b|\bIntroduction\b|\bKeywords\b", ch.text[m.end() :]
        )
        stop = m.end() + (end.start() if end else min(2500, len(ch.text) - m.end()))
        abstract = ch.text[m.end() : stop]
        body = ch.text[stop:] + " " + " ".join(p.text for p in pages if p is not ch)
        start = m.end()

        def locate(s, e, ch=ch, start=start):
            return ch.locate(start + s), snippet(ch.text, start + s, start + e)

        return abstract, body, locate
    return None


def replace_pfnums_keep(src: str, start: int, end: int) -> str:
    """The abstract with \\pfnum calls replaced by spaces plus their printed value, keeping the length."""
    from ..numbers.latex import PFNUM_RE

    seg = src[start:end]

    def sub(m: re.Match) -> str:
        val = m.group(3)
        return " " * (len(m.group(0)) - len(val)) + val

    return PFNUM_RE.sub(sub, seg)


# Hyperparameter tables mix precisions on purpose (learning rate 0.001, dropout 0.1).
_SETTINGS_TABLE_RE = re.compile(
    r"learning[ -]rate|\\(?:eta|lambda)\b.*(?:=|&)|batch[ -]size|weight[ -]decay|hyper-?param|optimi[sz]er|momentum|warm-?up|"
    r"dropout|epochs?\b|temperature|seed",
    re.I,
)


@rule(
    "NUM007",
    "mixed-decimals",
    MODULE,
    "warning",
    "A table column where most numbers have the same decimals and a few have fewer (48.8 among 60.61)",
    kinds=("tex",),
)
def mixed_precision(doc: Document, ctx: Context):
    a = analyse(doc, ctx)
    for rel, src in doc.tex_files.items():
        for t in find_tables(rel, src):
            if _SETTINGS_TABLE_RE.search(src, t.offset, t.end):
                continue
            cols: dict[int, list[tuple[int, Printed]]] = defaultdict(list)
            for cell in t.cells:
                if cell.header:
                    continue
                p = pure_cell_value(replace_pfnums(cell.text))
                if p is not None and p.value.as_tuple().exponent < 0:
                    cols[cell.col].append((cell.offset, p))
            for col, vals in sorted(cols.items()):
                if len(vals) < 4:
                    continue
                counts = Counter(-p.value.as_tuple().exponent for _, p in vals)
                common, n = counts.most_common(1)[0]
                if n == len(vals) or n / len(vals) < 0.75:
                    continue
                # Only flag values with fewer decimals than the rest ("48.8" among "60.61"): a dropped trailing zero
                # or a value copied from elsewhere. Extra decimals are usually a header row or a different quantity.
                odd = [(o, p) for o, p in vals if -p.value.as_tuple().exponent < common]
                if not odd:
                    continue
                # Columns spanning orders of magnitude are settings (learning rate 0.0001, momentum 0.9), not results.
                mags = [abs(p.value) for _, p in vals if p.value]
                if mags and max(mags) / min(mags) > 100:
                    continue
                off = odd[0][0]
                yield Finding(
                    "NUM007",
                    Severity.WARNING,
                    f"Column {col + 1} of this table uses {common} decimal place(s), except {', '.join(str(p) for _, p in odd[:4])}",
                    _loc(a, rel, off),
                    _snip(a, rel, off, off + 8),
                    "Round every value in a column to the same precision, so readers compare like with like.",
                )


__all__ = ["LATEX_SNIPPET"]
