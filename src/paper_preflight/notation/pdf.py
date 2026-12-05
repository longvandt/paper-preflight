"""Best-effort notation definitions from PDF text.

PDF text keeps no math structure, so only explicit sentences are used: "let x denote the input", "where η is the
learning rate", "we denote the loss by L". A symbol here is one Latin or Greek letter, possibly in a Unicode math
alphabet (𝑥, 𝐱), which is folded to the plain letter.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from ..model import Document
from . import meaning as M

_SYM = r"(?P<s>[A-Za-zͰ-Ͽ\U0001d400-\U0001d7ff])(?:\s?[_′'∗*]?)"
_PATTERNS = [
    re.compile(r"\b(?:let|letting)\s+" + _SYM + r"\s+(?:denote|be|represent)s?\s+(?P<m>[^.;:()]{3,120})", re.I),
    re.compile(r"\bwhere\s+" + _SYM + r"\s+(?:is|denotes|represents|stands for)\s+(?P<m>[^.;:()]{3,120})", re.I),
    re.compile(r"(?:^|[.,;]\s)" + _SYM + r"\s+(?:denotes|represents|stands for)\s+(?P<m>[^.;:()]{3,120})"),
    re.compile(r"\bwe\s+denote\s+(?P<m>[^.;:()$,]{3,80}?)\s+(?:by|as)\s*" + _SYM + r"(?=[\s.,;)])", re.I),
]


@dataclass
class PdfDef:
    meaning: str
    page: int
    pos: int
    snippet: str


def fold(ch: str) -> str:
    if ord(ch) >= 0x1D400:
        name = unicodedata.name(ch, "")
        base = unicodedata.normalize("NFKC", ch)
        return ("bold " if "BOLD" in name else "") + base
    return ch


_CACHE: dict[int, tuple[Document, dict]] = {}


def pdf_index(doc: Document) -> dict[str, list[PdfDef]]:
    hit = _CACHE.get(id(doc))
    if hit and hit[0] is doc:
        return hit[1]
    out: dict[str, list[PdfDef]] = {}
    for page_no, raw in enumerate(doc.pages, start=1):
        text = re.sub(r"\s+", " ", re.sub(r"(\w)-\n(\w)", r"\1\2", raw))
        for pat in _PATTERNS:
            for m in pat.finditer(text):
                sym = fold(m.group("s"))
                if sym.lower() in ("a", "i") and not re.search(r"[Ͱ-Ͽ]", sym):
                    # "let a ...", "where I is ..." are often words; only keep them before a clear verb
                    if not re.search(r"\b(?:denote|denotes|represents)\b", m.group(0)):
                        continue
                mean = M.noun_phrase(m.group("m"))
                if not mean:
                    continue
                a, b = max(0, m.start() - 30), min(len(text), m.end() + 30)
                out.setdefault(sym, []).append(PdfDef(mean, page_no, m.start(), text[a:b].strip()))
    _CACHE.clear()
    _CACHE[id(doc)] = (doc, out)
    return out
