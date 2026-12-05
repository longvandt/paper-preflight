"""Self-citations: how many references list one of the paper's own authors, compared with published papers.

Runs offline. The authors' names come from `identity` (blindlint.toml, --identity, or the web form): entries that
look like personal names are used, affiliations and handles are ignored. Names are matched as printed in reference
lists: "Jane Doe", "J. Doe", "Doe, J.", "Doe J" all match Jane Doe; "John Doe" does not.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from .refs import Reference

# Measured with eval/selfcite.py (see eval/selfcite.md) on the 59 ICLR 2025, NeurIPS 2024 and ICML 2024 papers of
# the eval corpus, with the same name matching as below: the share of references that list one of the paper's own
# authors. A random sample of 395 computer-science papers from 2023-2024 gives a similar tail (90th percentile
# 18.8%, 95th 26.7%) and a lower median (3.4%).
NORM_MEDIAN = 0.066
NORM_P90 = 0.167
NORM_P95 = 0.254
NORM_SAMPLE = "59 ICLR, NeurIPS and ICML papers"
MIN_SELF = 4  # below this many self-citations the ratio is not worth a warning, whatever the paper length

_NOT_NAME = re.compile(
    r"\b(univ|universit|institut|college|school|lab|laborator|department|dept|centre|center|inc|ltd|corp|gmbh|"
    r"research|group|team|academy|hospital|foundation|google|meta|microsoft|openai|deepmind|nvidia|amazon|apple|"
    r"ibm|alibaba|tencent|baidu|huawei|bytedance|samsung)",
    re.I,
)
_PARTICLES = {"van", "von", "de", "del", "della", "der", "den", "di", "da", "du", "le", "la", "dos", "das", "ter", "bin"}


@dataclass(frozen=True)
class Name:
    given: str  # first given name, as typed ("Jane", "Jean-Pierre")
    family: str  # family name with particles ("Doe", "van der Berg")

    @property
    def initial(self) -> str:
        return self.given[:1].upper()

    def __str__(self) -> str:
        return f"{self.given} {self.family}"


def _fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    return (
        s.replace("ß", "ss")
        .replace("ø", "o")
        .replace("Ø", "O")
        .replace("ł", "l")
        .replace("Ł", "L")
        .replace("đ", "d")
        .replace("Đ", "D")
    )


def parse_name(text: str) -> Name | None:
    """ "Jane Doe", "Jane Q. Doe", "Doe, Jane", "Ludwig van Beethoven" -> Name. None for affiliations and handles."""
    t = re.sub(r"\s+", " ", text.strip())
    if not t or _NOT_NAME.search(t) or re.search(r"[@/\d_]", t):
        return None
    if "," in t:
        family, _, given = (x.strip() for x in t.partition(","))
        given_tokens = given.split()
        if not family or not given_tokens:
            return None
        return Name(given_tokens[0].rstrip("."), family)
    tokens = t.split()
    if not 2 <= len(tokens) <= 5 or not all(tok[:1].isupper() or tok.lower() in _PARTICLES for tok in tokens):
        return None
    family_start = len(tokens) - 1
    for k in range(1, len(tokens) - 1):
        if tokens[k].lower() in _PARTICLES:
            family_start = k
            break
    return Name(tokens[0].rstrip("."), " ".join(tokens[family_start:]))


def names_from_identity(identity: list[str]) -> list[Name]:
    out = []
    for term in identity:
        n = parse_name(term)
        if n and n not in out:
            out.append(n)
    return out


def _name_pattern(n: Name) -> re.Pattern:
    fam = r"\s+".join(re.escape(_fold(p)) for p in n.family.split())
    giv = re.escape(_fold(n.given))
    ini = re.escape(_fold(n.initial))
    middle = r"(?:\s*[A-Z][a-z]*\.?(?:-[A-Z]\.?)?)*"  # middle names or initials: "Jane Q. Doe", "J. Q. Doe"
    initial = rf"{ini}\.?(?:-[A-Z]\.?)?"  # "J.", "J", "J.-P."
    forms = [
        rf"{giv}{middle}\s+{fam}",  # Jane Doe, Jane Q. Doe
        rf"{initial}{middle}\s*{fam}",  # J. Doe, J.Q. Doe
        rf"{fam},\s*(?:{giv}|{initial})",  # Doe, Jane / Doe, J.
        rf"{fam}\s+{ini}[A-Z]?(?=[,.;\s]|$)",  # Doe J, Doe JQ (Vancouver)
    ]
    return re.compile(r"(?<![\w-])(?:" + "|".join(forms) + r")(?![\w-])")


def author_text(ref: Reference) -> str:
    """The part of a reference that holds its authors."""
    if ref.author_text:
        return ref.author_text
    raw = re.sub(r"^\s*(\[\d+\]|\d{1,3}\.)\s*", "", ref.raw)
    if ref.title:
        i = raw.find(ref.title[:20])
        if i > 0:
            return raw[:i]
    m = re.search(r"\(?(19|20)\d{2}[a-z]?\)?", raw)
    return raw[: m.start()] if m and m.start() > 0 else raw[:200]


@dataclass
class SelfCitations:
    names: list[Name]
    total: int  # references with an author list
    self_refs: list[tuple[Reference, Name]]

    @property
    def ratio(self) -> float:
        return len(self.self_refs) / self.total if self.total else 0.0


def self_citations(refs: list[Reference], names: list[Name]) -> SelfCitations:
    pats = [(n, _name_pattern(n)) for n in names]
    hits = []
    total = 0
    for ref in refs:
        text = _fold(author_text(ref))
        if not text.strip():
            continue
        total += 1
        for n, p in pats:
            if p.search(text):
                hits.append((ref, n))
                break
    return SelfCitations(names, total, hits)
