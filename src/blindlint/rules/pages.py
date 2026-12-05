"""Pages module: page limits and required sections for a chosen venue."""

from __future__ import annotations

import re
from collections.abc import Iterator

from ..model import Document, Finding, Location, Severity
from ..registry import Context, rule
from ..venues import Venue

MODULE = "pages"

# Text before a heading on the same page has to be this long (letters only) to count as main text.
_MIN_LETTERS_FOR_PARTIAL_PAGE = 300


def heading_pattern(names: tuple[str, ...]) -> re.Pattern:
    """A heading alone on its line, optionally numbered ("6", "6.", "A", "A.1"), with or without a review line number.

    ICLR's review mode puts line numbers before the text ("412 References"); NeurIPS's puts them right after it
    with no space ("References325").
    """
    # Small-caps headings often come out of the PDF with the first letter split off: "A CKNOWLEDGMENTS".
    alts = "|".join(r"\s*".join(re.escape(w[0]) + r" ?" + re.escape(w[1:]) for w in n.split()) for n in names)
    return re.compile(
        r"^[ \t]*(?:\d{1,4}[ \t]+)?(?:(?:\d+|[A-Z])(?:\.\d+)*\.?[ \t]+)?(" + alts + r")[ \t]*:?[ \t]*(?:\d{1,4})?[ \t]*$",
        re.IGNORECASE | re.MULTILINE,
    )


def tex_heading_pattern(names: tuple[str, ...]) -> re.Pattern:
    alts = "|".join(r"\s+".join(re.escape(w) for w in n.split()) for n in names)
    return re.compile(r"\\(?:section|chapter|subsection)\*?\s*\{\s*(" + alts + r")\s*\}", re.IGNORECASE)


_REFERENCE_WORDS = re.compile(r"r\s?eferences|b\s?ibliography", re.IGNORECASE)
_YEAR = re.compile(r"\b(?:19|20)\d\d\b")


def _is_stray_reference_label(doc: Document, page: int, m: re.Match) -> bool:
    """A "References" line that is not followed by a bibliography, e.g. a label inside a figure."""
    if not _REFERENCE_WORDS.fullmatch(m.group(1)):
        return False
    after = doc.pages[page - 1][m.end() :] + "\n".join(doc.pages[page : page + 1])
    return len(_YEAR.findall(after[:3000])) < 5


def main_text_pages(doc: Document, venue: Venue) -> tuple[int | None, str | None]:
    """Return (pages of main text, heading that ends it), or (None, None) if no end heading is found."""
    pat = heading_pattern(venue.all_exempt)
    matches = [(i, m) for i, raw in enumerate(doc.pages, start=1) for m in pat.finditer(raw)]
    # Skip "References" lines that no bibliography follows (a label inside a figure), unless nothing else is found.
    real = [(i, m) for i, m in matches if not _is_stray_reference_label(doc, i, m)]
    for i, m in (real or matches)[:1]:
        raw = doc.pages[i - 1]
        letters = len(re.findall(r"[A-Za-z]", raw[: m.start()]))
        pages = i if letters >= _MIN_LETTERS_FOR_PARTIAL_PAGE else i - 1
        return pages, m.group(1).strip()
    return None, None


@rule(
    "PAGE001",
    "page-limit",
    MODULE,
    "error",
    "Main text (everything before the references or the venue's other exempt sections) is longer than the venue allows.",
    kinds=("pdf",),
)
def page_limit(doc: Document, ctx: Context) -> Iterator[Finding]:
    venue = ctx.venue
    if venue is None or venue.max_pages is None:
        return
    total = len(doc.pages)
    pages, heading = main_text_pages(doc, venue)
    loc = Location(doc.name)
    if pages is None:
        sev = Severity.ERROR if total > venue.max_pages else Severity.WARNING
        yield Finding(
            "PAGE001",
            sev,
            f"Could not find where the main text ends (no References heading); the PDF has {total} pages, "
            f"{venue.name} allows {venue.max_pages}",
            loc,
            hint="Check the page count by hand.",
        )
        return
    if pages > venue.max_pages:
        yield Finding(
            "PAGE001",
            Severity.ERROR,
            f'Main text runs to page {pages} before "{heading}"; {venue.name} allows {venue.max_pages}',
            Location(doc.name, page=pages),
            hint=venue.notes or None,
        )
    else:
        yield Finding(
            "PAGE001",
            Severity.INFO,
            f'Main text is {pages} of {venue.max_pages} allowed pages (ends at "{heading}")',
            loc,
        )


@rule(
    "PAGE002",
    "required-sections",
    MODULE,
    "error",
    'Sections the venue requires, such as "Limitations" for ACL Rolling Review.',
)
def required_sections(doc: Document, ctx: Context) -> Iterator[Finding]:
    venue = ctx.venue
    if venue is None:
        return
    for heading, severity, why in venue.required_sections:
        if doc.kind == "pdf":
            pat = heading_pattern((heading,))
            found = any(pat.search(p) for p in doc.pages)
        else:
            pat = tex_heading_pattern((heading,))
            found = any(pat.search(src) for src in doc.tex_files.values())
        if not found:
            yield Finding(
                "PAGE002",
                Severity(severity),
                f'No "{heading}" section found',
                Location(doc.name),
                hint=why,
            )


@rule(
    "PAGE003",
    "total-page-limit",
    MODULE,
    "error",
    "The whole PDF, references included, is longer than the venue allows (e.g. AAAI: 9 pages in total).",
    kinds=("pdf",),
)
def total_page_limit(doc: Document, ctx: Context) -> Iterator[Finding]:
    venue = ctx.venue
    if venue is None or venue.max_total_pages is None:
        return
    total = len(doc.pages)
    if total > venue.max_total_pages:
        yield Finding(
            "PAGE003",
            Severity.ERROR,
            f"The PDF has {total} pages; {venue.name} allows {venue.max_total_pages} in total, references included",
            Location(doc.name, page=venue.max_total_pages + 1),
            hint=venue.notes or None,
        )
