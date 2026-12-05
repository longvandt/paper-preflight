"""Decide whether a database record is the paper a reference points to."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher

from .refs import Reference

TITLE_MATCH = 0.88  # similarity at or above which two titles are taken to be the same paper
TITLE_CLOSE = 0.70  # below this, a record found by DOI is "a different paper"


@dataclass
class Record:
    source: str
    title: str
    authors: list[str]  # full names as the source gives them
    year: int | None = None
    doi: str | None = None
    url: str | None = None


@dataclass
class Match:
    record: Record
    title: float  # 0..1
    authors_ok: bool | None  # None when either side lists no authors
    year_ok: bool | None  # None when either side has no year

    @property
    def title_ok(self) -> bool:
        return self.title >= TITLE_MATCH

    @property
    def good(self) -> bool:
        return self.title_ok and self.authors_ok is not False and self.year_ok is not False


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.lower().replace("ß", "ss").replace("ø", "o").replace("ł", "l")
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return s.strip()


def title_similarity(candidate: str, ref: Reference) -> float:
    a = norm(candidate)
    if not a:
        return 0.0
    best = 0.0
    if ref.title:
        b = norm(ref.title)
        best = SequenceMatcher(None, a, b).ratio()
        # one title is the other plus a subtitle ("BERT" vs "BERT: Pre-training of ...")
        short, long_ = sorted((a, b), key=len)
        if len(short.split()) >= 4 and long_.startswith(short):
            best = max(best, 0.95)
    if best < TITLE_MATCH and ref.raw:
        best = max(best, _best_window(a, norm(ref.raw)))
    return best


def _best_window(title: str, text: str) -> float:
    """Best similarity between the title and any run of words in the reference text of about the same length."""
    tw, xw = title.split(), text.split()
    if not tw or not xw:
        return 0.0
    best = 0.0
    for length in {max(1, len(tw) - 1), len(tw), len(tw) + 1}:
        for i in range(0, max(1, len(xw) - length + 1)):
            r = SequenceMatcher(None, title, " ".join(xw[i : i + length])).ratio()
            if r > best:
                best = r
    return best


def _name_tokens(full_name: str) -> list[str]:
    tokens = [t for t in norm(re.sub(r"\d+", " ", full_name)).split() if len(t) > 1]
    return tokens


def authors_agree(record_authors: list[str], ref: Reference) -> bool | None:
    """True if at least one of the record's first five authors appears in the reference."""
    cands = [_name_tokens(a) for a in record_authors[:5]]
    cands = [c for c in cands if c]
    if not cands:
        return None
    if ref.authors:
        families = {t for a in ref.authors for t in norm(a).split() if len(t) > 1}
        if not families:
            return None
        return any(c[-1] in families or c[0] in families for c in cands)
    words = set(norm(ref.raw).split())
    if len(words) < 4:
        return None
    return any(c[-1] in words or (len(c) > 1 and c[0] in words and len(c[0]) > 2) for c in cands)


def compare(ref: Reference, record: Record) -> Match:
    year_ok = None
    if ref.year and record.year:
        year_ok = abs(ref.year - record.year) <= 1
    return Match(record, title_similarity(record.title, ref), authors_agree(record.authors, ref), year_ok)
