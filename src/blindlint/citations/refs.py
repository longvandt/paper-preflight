"""Find the references of a paper: from .bib files, LaTeX \\bibitem lists, or the References section of a PDF."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from ..model import Document, Location
from .bibtex import BibEntry, latex_to_text, parse_bibtex, split_authors

DOI_RE = re.compile(r"\b(10\.\d{4,9}/[^\s\"<>{}]+)", re.IGNORECASE)
ARXIV_RE = re.compile(
    r"(?:arxiv\.org/(?:abs|pdf)/|arxiv[\s:,]*(?:preprint[\s:,]*)?(?:arxiv[\s:]*)?|10\.48550/arxiv\.|corr[\s,]*abs/)"
    r"(\d{4}\.\d{4,5}|[a-z\-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?",
    re.IGNORECASE,
)
YEAR_RE = re.compile(r"(?<![\d.])(19[5-9]\d|20[0-4]\d)(?![\d])")

# Entry types that are usually not indexed by bibliographic databases; they are only checked when they carry an ID.
UNINDEXED_TYPES = {"online", "software", "manual", "dataset", "electronic", "www", "webpage", "misc", "unpublished"}
# Entry types where "not found" is weak evidence (books, theses, reports are patchily indexed).
WEAK_TYPES = {
    "book",
    "inbook",
    "incollection",
    "techreport",
    "report",
    "phdthesis",
    "mastersthesis",
    "thesis",
    "booklet",
    "proceedings",
}


@dataclass
class Reference:
    raw: str  # the reference as printed (PDF, \bibitem) or a one-line summary (BibTeX)
    location: Location
    label: str  # "[12]", a BibTeX key, or "reference 12"
    title: str | None = None
    authors: list[str] = field(default_factory=list)  # family names, when known
    year: int | None = None
    doi: str | None = None
    arxiv: str | None = None
    venue: str | None = None
    kind: str = "pdf"  # BibTeX entry type, or "pdf"/"bibitem"
    author_text: str = ""  # the author list as written (BibTeX), for self-citation matching

    @property
    def weak(self) -> bool:
        return self.kind in WEAK_TYPES

    def query_text(self) -> str:
        """A free-text citation string for bibliographic search engines."""
        if self.kind in ("pdf", "bibitem"):
            return re.sub(r"^\s*(\[\d+\]|\d{1,3}\.)\s*", "", self.raw)[:300]
        parts = [", ".join(self.authors[:3]), self.title or "", str(self.year or ""), self.venue or ""]
        return " ".join(p for p in parts if p)[:300]

    def describe(self) -> str:
        who = ""
        if self.authors:
            who = self.authors[0] + (
                " et al." if len(self.authors) > 2 else f" and {self.authors[1]}" if len(self.authors) == 2 else ""
            )
        head = f"{who} ({self.year})" if who and self.year else who or (str(self.year) if self.year else "")
        if self.title:
            return f"{head}: {self.title}" if head else self.title
        return head or self.raw[:160]


# ------------------------------------------------------------------ identifiers


def find_doi(text: str) -> str | None:
    m = DOI_RE.search(text)
    if not m:
        return None
    doi = m.group(1).rstrip(".,;:)]}'\"")
    return doi.lower()


def find_arxiv(text: str) -> str | None:
    m = ARXIV_RE.search(text)
    return m.group(1) if m else None


def find_year(text: str) -> int | None:
    cleaned = DOI_RE.sub(" ", text)
    cleaned = ARXIV_RE.sub(" ", cleaned)
    cleaned = re.sub(r"https?://\S+", " ", cleaned)
    m = YEAR_RE.search(cleaned)
    return int(m.group(1)) if m else None


# ------------------------------------------------------------------ BibTeX


def from_bib_entry(e: BibEntry, file: str) -> Reference:
    blob = " ".join(e.fields.values())
    doi = e.get("doi") or None
    if doi:
        doi = re.sub(r"^https?://(dx\.)?doi\.org/", "", doi.strip(), flags=re.I).lower()
    else:
        doi = find_doi(e.get("url"))
    arxiv = None
    eprint = e.get("eprint")
    if eprint and (e.get("archiveprefix", "arxiv").lower() == "arxiv" or re.fullmatch(r"\d{4}\.\d{4,5}(v\d+)?", eprint)):
        arxiv = re.sub(r"v\d+$", "", eprint.strip())
    arxiv = arxiv or find_arxiv(blob)
    if doi and doi.startswith("10.48550/arxiv."):
        arxiv = arxiv or doi.split("arxiv.", 1)[1]
    year = None
    ym = YEAR_RE.search(e.get("year") or e.get("date"))
    if ym:
        year = int(ym.group(1))
    authors = split_authors(e.get("author") or e.get("editor"))
    title = e.get("title") or None
    venue = e.get("journal") or e.get("booktitle") or None
    ref = Reference(
        raw="",
        location=Location(file, line=e.line, where=f"@{e.type}{{{e.key}}}"),
        label=e.key,
        title=title,
        authors=authors,
        year=year,
        doi=doi,
        arxiv=arxiv,
        venue=venue,
        kind=e.type,
        author_text=" and ".join(_bib_names(e.get("author") or e.get("editor"))),
    )
    ref.raw = ref.describe()
    return ref


def _bib_names(field_value: str) -> list[str]:
    """Full names from a BibTeX author field, in "First Last" or "Last, First" form as written."""
    return [n.strip() for n in re.split(r"\s+and\s+", latex_to_text(field_value)) if n.strip() and n.strip() != "others"]


def should_check(ref: Reference) -> bool:
    if ref.doi or ref.arxiv:
        return True
    if ref.kind in ("pdf", "bibitem"):
        return ref.year is not None and len(ref.raw) >= 25
    if not ref.title:
        return False
    if ref.kind in UNINDEXED_TYPES:
        return False
    return True


# ------------------------------------------------------------------ LaTeX

_CITE_RE = re.compile(r"\\(?:no)?cite[a-zA-Z]*\*?\s*(?:\[[^\]]*\]\s*){0,2}\{([^}]*)\}")
_BIB_RE = re.compile(r"\\(?:bibliography|addbibresource|addglobalbib)\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}")
_BIBITEM_RE = re.compile(r"\\bibitem\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}")


def tex_references(doc: Document) -> list[Reference]:
    root = doc.path if doc.path.is_dir() else doc.path.parent
    cited: set[str] = set()
    cite_all = False
    bib_names: list[str] = []
    bibitems: list[Reference] = []
    for rel, src in doc.tex_files.items():
        for m in _CITE_RE.finditer(src):
            for key in m.group(1).split(","):
                key = key.strip()
                if key == "*":
                    cite_all = True
                elif key:
                    cited.add(key)
        for m in _BIB_RE.finditer(src):
            bib_names.extend(n.strip() for n in m.group(1).split(",") if n.strip())
        bibitems.extend(_bibitems(rel, src))

    refs: list[Reference] = []
    seen_files = set()
    for name in bib_names:
        for cand in (root / name, root / f"{name}.bib"):
            if cand.is_file() and cand.suffix == ".bib" and cand not in seen_files:
                seen_files.add(cand)
                try:
                    rel = str(cand.relative_to(root))
                except ValueError:
                    rel = str(cand)
                text = cand.read_text(encoding="utf-8", errors="replace")
                for e in parse_bibtex(text):
                    if cite_all or not cited or e.key in cited:
                        refs.append(from_bib_entry(e, rel))
                break
    seen_keys = {r.label for r in refs}
    refs.extend(b for b in bibitems if b.label not in seen_keys and (cite_all or not cited or b.label in cited))
    return refs


def _bibitems(rel: str, src: str) -> list[Reference]:
    out = []
    matches = list(_BIBITEM_RE.finditer(src))
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(src)
        body = src[m.end() : end]
        body = body.split("\\end{thebibliography}")[0]
        text = latex_to_text(re.sub(r"\\newblock", " ", body))
        line = src.count("\n", 0, m.start()) + 1
        ref = _from_text(text, Location(rel, line=line, where=f"\\bibitem{{{m.group(1)}}}"), m.group(1))
        ref.kind = "bibitem"
        out.append(ref)
    return out


def bib_references(doc: Document) -> list[Reference]:
    refs = []
    for rel, src in doc.tex_files.items():
        refs.extend(from_bib_entry(e, rel) for e in parse_bibtex(src))
    return refs


# ------------------------------------------------------------------ PDF

_HEADING_RE = re.compile(
    r"^\s*(?:\d+\.?|[A-Z]\.?)?\s*(References|REFERENCES|Bibliography|BIBLIOGRAPHY|Works Cited|Literature Cited|R\s?EFERENCES)\s*$"
)
_STOP_RE = re.compile(
    r"^\s*(?:[A-Z]\.?\s+)?(Appendix|Appendices|APPENDIX|Supplementary Materials?|Supplemental Materials?|"
    r"(?:NeurIPS )?Paper Checklist|Checklist|Technical Appendices)\b"
)
# "A Additional experiments", "B.1 Proofs": an appendix section heading right after the last reference
_APPENDIX_HEADING = re.compile(r"^[A-H](?:\.\d+)?\s+[A-Z][a-z]+(?:\s+[a-zA-Z\-]+){0,6}$")
_CONTINUATION = re.compile(
    r"^(In|In:|Proceedings|Proc\.|Advances|arXiv|URL|Journal|Transactions|Association|Conference|International|"
    r"IEEE|ACM|Springer|Elsevier|pp\.|pages|volume|Vol\.|doi|DOI|https?:|Curran|PMLR|OpenReview|Annual|Workshop|"
    r"Findings|Computational|Neural|Machine|Learning|Science|Nature|Technical|Preprint|CoRR|abs/|ISBN|Online|"
    r"Available|Accessed|Retrieved|The\s+\w+\s+(?:Conference|Workshop)|European|Asian|North American|AAAI|"
    r"Empirical|Meeting|Society|Press|University|Institute|Letters|Review)\b"
)
_AUTHOR_START = re.compile(r"^(?:[A-Z][\w'’\-]+|[A-Z]\.|(?:van|von|de|del|der|di|da|le|la)\s)")


def pdf_references(doc: Document) -> list[Reference]:
    lines: list[tuple[int, str]] = []
    started = False
    for page_no, raw in enumerate(doc.pages, start=1):
        for line in raw.split("\n"):
            s = line.strip()
            if not started:
                if _HEADING_RE.match(s):
                    started = True
                continue
            if (_STOP_RE.match(s) and len(s) < 80) or (_APPENDIX_HEADING.match(s) and lines and lines[-1][1].endswith(".")):
                return _split_entries(lines, doc.name)
            if not s or re.fullmatch(r"\d{1,3}", s):  # blank or a page number
                continue
            lines.append((page_no, s))
    return _split_entries(lines, doc.name) if started else []


def _split_entries(lines: list[tuple[int, str]], file: str) -> list[Reference]:
    if not lines:
        return []
    bracket = sum(1 for _, s in lines if re.match(r"^\[\d{1,3}\]", s))
    numbered = sum(1 for _, s in lines if re.match(r"^\d{1,3}\.\s+\S", s))
    groups: list[tuple[int, list[str]]] = []

    def start(page: int, s: str) -> None:
        groups.append((page, [s]))

    for page, s in lines:
        if not groups:
            start(page, s)
            continue
        current = " ".join(groups[-1][1])
        if bracket >= 3:
            new = bool(re.match(r"^\[\d{1,3}\]", s))
        elif numbered >= 3:
            new = bool(re.match(r"^\d{1,3}\.\s+\S", s)) and len(current) > 30
        else:
            ends = re.search(r"(\.|\d{4}[a-z]?\)?\.?|\S+/\S+)$", current)
            has_year = YEAR_RE.search(current) is not None
            new = bool(
                ends
                and has_year
                and _AUTHOR_START.match(s)
                and not _CONTINUATION.match(s)
                and len(current) > 40
                and not re.search(r"\b(?:In|and|of|the|for|on|with|et)$", current)
            )
        if new:
            start(page, s)
        else:
            groups[-1][1].append(s)

    refs = []
    for i, (page, parts) in enumerate(groups, start=1):
        text = _join_lines(parts)
        m = re.match(r"^\[(\d{1,3})\]|^(\d{1,3})\.\s", text)
        n = (m.group(1) or m.group(2)) if m else str(i)
        label = f"[{n}]" if bracket >= 3 or numbered >= 3 else f"reference {i}"
        refs.append(
            _from_text(text, Location(file, page=page, where=f"reference {label if label.startswith('[') else i}"), label)
        )
    return refs


def _join_lines(parts: list[str]) -> str:
    text = ""
    for p in parts:
        if text.endswith("-") and p[:1].islower() and not re.search(r"https?://\S*$", text):
            text = text[:-1] + p
        elif text.endswith(("/", "-")) and re.search(r"https?://\S*$|10\.\d+/\S*$", text):
            text += p  # URLs and DOIs broken across lines
        else:
            text = f"{text} {p}" if text else p
    return re.sub(r"\s+", " ", text).strip()


_SENT_SPLIT = re.compile(r"(?<=[a-z0-9\)\]\?!”\"])\.\s+(?=[A-Z0-9“\"(])")


def _from_text(text: str, location: Location, label: str) -> Reference:
    body = re.sub(r"^\s*(\[\d{1,3}\]|\d{1,3}\.)\s*", "", text)
    return Reference(
        raw=text,
        location=location,
        label=label,
        title=guess_title(body),
        year=find_year(body),
        doi=find_doi(body),
        arxiv=find_arxiv(body),
    )


def guess_title(body: str) -> str | None:
    """Best-effort title from a formatted reference. Matching does not rely on it alone."""
    q = re.search(r"[“\"]([^”\"]{12,300}?)[,.]?[”\"]", body)
    if q and len(q.group(1).split()) >= 2:
        return q.group(1).strip(" ,.")
    segs = [s.strip() for s in _SENT_SPLIT.split(body) if s.strip()]
    if len(segs) < 2:
        return None
    for i, seg in enumerate(segs[:-1]):
        if re.fullmatch(r"\(?(19|20)\d{2}[a-z]?\)?", seg) or re.search(r"\((19|20)\d{2}[a-z]?\)$", seg):
            cand = segs[i + 1]
            break
    else:
        cand = segs[1]
    cand = re.sub(r"^In\s.*", "", cand).strip(" ,.")
    words = cand.split()
    if 2 <= len(words) <= 40:
        return cand
    return None


def references_for(doc: Document) -> list[Reference]:
    if doc.kind == "pdf":
        return pdf_references(doc)
    if doc.kind == "bib":
        return bib_references(doc)
    return tex_references(doc)


def read_bib_file(path: Path) -> list[Reference]:
    return [from_bib_entry(e, path.name) for e in parse_bibtex(path.read_text(encoding="utf-8", errors="replace"))]
