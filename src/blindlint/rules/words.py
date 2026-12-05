"""Word limits: main text and abstract, for venues that count words (Nature, Science, PNAS, many journals).

Counting words in a PDF is approximate: captions, table cells and equations that sit in the main text are counted
too, so a PDF that is a few percent over is a warning, not an error. From LaTeX source the count skips figures,
tables, math, citations and labels, which is close to how journals count.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from ..model import Document, Finding, Location, Severity
from ..notation.tex import flatten
from ..registry import Context, rule
from ..venues import Venue
from .pages import heading_pattern

MODULE = "pages"

# A PDF count this far over the limit is an error; closer than this it may be captions or equations.
PDF_TOLERANCE = 0.10

_WORD = re.compile(r"[^\W_](?:[\w'’.\-]*\w)?")
_ABSTRACT_START = re.compile(r"^[ \t]*(?:\d{1,4}[ \t]+)?A ?BSTRACT\b[ \t]*[.:—–\-]?[ \t]*", re.IGNORECASE | re.MULTILINE)
# What usually follows an abstract: keywords, the first section, or an ACM/IEEE block.
_ABSTRACT_END = re.compile(
    r"^[ \t]*(?:\d{1,4}[ \t]+)?(?:"
    r"(?:(?:1|I)\.?[ \t]+)?(?:Introduction|INTRODUCTION|I ?NTRODUCTION|Background|Main)[ \t]*(?:\d{1,4})?[ \t]*$"
    r"|(?:Keywords|Key ?words|KEYWORDS|K ?EYWORDS|Index Terms|INDEX TERMS|CCS Concepts|CCS CONCEPTS|ACM Reference Format)\b"
    r"|Significance(?: Statement)?[ \t]*$"
    r"|(?:1|I)\.?[ \t]+[A-Z][A-Za-z\-]+(?:[ \t]+[A-Za-z\-]+){0,5}[ \t]*$"  # any first numbered section, e.g. "1 Method"
    r")",
    re.MULTILINE,
)


# Lines at the foot of the first page that are not part of the abstract: footnote marks, venue lines, arXiv stamps.
_FOOTNOTE = re.compile(
    r"\n(?=[ \t]*(?:[∗*†‡§¶]|\d{1,2}[ \t]?[A-Z][a-z]|arXiv:|Preprint\b|Under review\b|\d+(?:st|nd|rd|th) Conference\b))"
)


def count_words(text: str) -> int:
    """Words in plain text, ignoring review line numbers and joining words hyphenated across lines."""
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)
    text = re.sub(r"(?m)^[ \t]*\d{1,4}[ \t]+", "", text)  # ICLR-style line numbers in front
    text = re.sub(r"(?m)(?<=[A-Za-z.,;:)])\d{1,4}[ \t]*$", "", text)  # NeurIPS-style, glued after the text
    return sum(1 for _ in _WORD.finditer(text))


# --------------------------------------------------------------------------- PDF


def pdf_sections(doc: Document, venue: Venue) -> tuple[str | None, str, str | None]:
    """(abstract text or None, main text, heading that ends the main text or None)."""
    full = "\n\f\n".join(doc.pages)
    end_pat = heading_pattern(venue.all_exempt)
    end = end_pat.search(full)
    end_heading = end.group(1).strip() if end else None
    body = full[: end.start()] if end else full
    abstract = None
    start = _ABSTRACT_START.search(body)
    if start:
        stop = _ABSTRACT_END.search(body, start.end())
        page_end = body.find("\n\f\n", start.end())  # pages are joined with a form feed
        if stop and (page_end < 0 or stop.start() < page_end):
            abstract = body[start.end() : stop.start()]
            body = body[stop.start() :]
        elif page_end >= 0:
            # The first section starts on the next page: the abstract runs to the footnotes of its page.
            abstract = _FOOTNOTE.split(body[start.end() : page_end], maxsplit=1)[0]
            body = body[start.end() + len(abstract) :]
        else:
            body = body[start.end() :]
    return abstract, body, end_heading


# --------------------------------------------------------------------------- LaTeX

_TEX_DROP_ENVS = (
    r"figure\*?|table\*?|wrapfigure|wraptable|algorithm\*?|algorithmic|equation\*?|align\*?|alignat\*?|gather\*?"
    r"|multline\*?|eqnarray\*?|displaymath|math|tabular\*?|tabularx|longtable|thebibliography"
)
_TEX_DROP = [
    re.compile(r"\\begin\s*\{(" + _TEX_DROP_ENVS + r")\}.*?\\end\s*\{\1\}", re.S),
    re.compile(r"\$\$.*?\$\$|\\\[.*?\\\]|\\\(.*?\\\)|(?<!\\)\$.*?(?<!\\)\$", re.S),
    re.compile(
        r"\\(?:url|href|label|ref|eqref|cref|Cref|autoref|pageref|cite[a-zA-Z]*|includegraphics)\*?(?:\[[^\]]*\])*\{[^}]*\}"
    ),
    re.compile(r"\\(?:footnote|thanks|marginpar|todo)\s*(?:\[[^\]]*\])?\{(?:[^{}]|\{[^{}]*\})*\}"),
]
_TEX_COMMAND = re.compile(r"\\[A-Za-z@]+\*?(?:\s*\[[^\]]*\])?")


def detex(src: str) -> str:
    for pat in _TEX_DROP:
        src = pat.sub(" ", src)
    src = _TEX_COMMAND.sub(" ", src)  # keep the arguments: \emph{word} counts as "word"
    src = re.sub(r"\\.", " ", src)
    return re.sub(r"[{}~&]", " ", src)


def _balanced(text: str, open_at: int) -> int:
    """Index just after the brace group that starts at text[open_at] == '{'."""
    depth = 0
    for i in range(open_at, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return i + 1
    return len(text)


def tex_sections(doc: Document, venue: Venue) -> tuple[str | None, str, str | None]:
    """(abstract source or None, main text source, what ends the main text or None), from the flattened project."""
    flat = flatten(doc)
    text = flat.text[flat.body_start :]
    abstract = None
    after_abstract = 0
    m = re.search(r"\\begin\s*\{abstract\}(.*?)\\end\s*\{abstract\}", text, re.S)
    if m:
        abstract, after_abstract = m.group(1), m.end()
    else:
        m = re.search(r"\\abstract\s*\{", text)
        if m:
            close = _balanced(text, m.end() - 1)
            abstract, after_abstract = text[m.end() : close - 1], close
    if not abstract:
        mt = re.search(r"\\maketitle\b", text)
        after_abstract = mt.end() if mt else 0
    names = "|".join(r"\s+".join(re.escape(w) for w in n.split()) for n in venue.all_exempt)
    stops = [
        r"\\bibliography\s*\{",
        r"\\printbibliography\b",
        r"\\begin\s*\{thebibliography\}",
        r"\\end\s*\{document\}",
        r"\\(?:section|chapter)\*?\s*\{\s*(?:" + names + r")\s*\}",
    ]
    if not venue.appendix_counts:
        stops.append(r"\\appendix\b|\\begin\s*\{appendix|\\begin\s*\{appendices\}")
    stop = re.compile("|".join(stops), re.IGNORECASE).search(text, after_abstract)
    body = text[after_abstract : stop.start()] if stop else text[after_abstract:]
    return abstract, body, (stop.group(0).strip() if stop else None)


# --------------------------------------------------------------------------- rules


def _verdict(count: int, limit: int, from_pdf: bool) -> Severity:
    if count <= limit:
        return Severity.INFO
    if from_pdf and count <= limit * (1 + PDF_TOLERANCE):
        return Severity.WARNING
    return Severity.ERROR


def _sections(doc: Document, venue: Venue):
    return pdf_sections(doc, venue) if doc.kind == "pdf" else tex_sections(doc, venue)


@rule(
    "WORD001",
    "word-limit",
    MODULE,
    "error",
    "Main text (after the abstract, before the references and the venue's other exempt sections) has more words "
    "than the venue allows, e.g. Nature articles.",
    kinds=("pdf", "tex"),
)
def word_limit(doc: Document, ctx: Context) -> Iterator[Finding]:
    venue = ctx.venue
    if venue is None or venue.max_words is None:
        return
    _, body, end = _sections(doc, venue)
    from_pdf = doc.kind == "pdf"
    n = count_words(body if from_pdf else detex(body))
    sev = _verdict(n, venue.max_words, from_pdf)
    about = "about " if from_pdf else ""
    where = f' (counted up to "{end}")' if end else " (no References heading found, so the whole text was counted)"
    if sev is Severity.INFO:
        msg = f"Main text is {about}{n:,} of {venue.max_words:,} allowed words{where}"
        hint = None
    else:
        msg = f"Main text has {about}{n:,} words; {venue.name} allows {venue.max_words:,}{where}"
        hint = (
            "Counted from the PDF text, so captions, table cells and equations are included; "
            "check with the LaTeX source or the venue's own counting rules."
            if from_pdf
            else None
        )
        hint = " ".join(x for x in (hint, venue.notes) if x) or None
    yield Finding("WORD001", sev, msg, Location(doc.name), hint=hint)


@rule(
    "WORD002",
    "abstract-word-limit",
    MODULE,
    "error",
    "The abstract has more words than the venue allows (e.g. Nature: about 200 words, PNAS: 250).",
    kinds=("pdf", "tex"),
)
def abstract_word_limit(doc: Document, ctx: Context) -> Iterator[Finding]:
    venue = ctx.venue
    if venue is None or venue.max_abstract_words is None:
        return
    abstract, _, _ = _sections(doc, venue)
    loc = Location(doc.name, page=1 if doc.kind == "pdf" else None)
    if abstract is None:
        yield Finding(
            "WORD002",
            Severity.WARNING,
            f"Could not find the abstract; {venue.name} allows {venue.max_abstract_words} words in it",
            loc,
            hint='Check the abstract length by hand, or start it with an "Abstract" heading.',
        )
        return
    from_pdf = doc.kind == "pdf"
    n = count_words(abstract if from_pdf else detex(abstract))
    sev = _verdict(n, venue.max_abstract_words, from_pdf)
    about = "about " if from_pdf else ""
    if sev is Severity.INFO:
        msg = f"Abstract is {about}{n} of {venue.max_abstract_words} allowed words"
    else:
        msg = f"Abstract has {about}{n} words; {venue.name} allows {venue.max_abstract_words}"
    yield Finding("WORD002", sev, msg, loc)
