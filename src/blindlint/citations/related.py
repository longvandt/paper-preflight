"""Related work the paper may have missed, found through the citation graph in OpenAlex.

Two signals, both from the papers you already cite:

* co-citation: a paper that many of your references cite is likely a foundation of your topic;
* coupling: a paper that cites many of your references is likely working on your topic (often recent work).

Nothing about the paper itself is sent: only the identifiers of the references that were found. The scoring is
plain counting, so every suggestion says why it was made ("cited by 6 of your 41 references").
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from collections.abc import Generator
from dataclasses import dataclass, field
from urllib.parse import urlencode

from .match import TITLE_MATCH, norm, title_similarity
from .refs import Reference
from .sources import Request, Response, Settings

OA = "https://api.openalex.org/works?"
BATCH = 50  # OpenAlex accepts up to 100 values in one OR filter; 50 keeps URLs short
CITING_PAGE = 200
MAX_CITING_SEEDS = 100
GENERIC_CITES = 5000  # references cited this often (Adam, ResNet) say little about the topic; skip them as seeds
SKIP_TYPES = {"erratum", "retraction", "paratext", "editorial", "letter", "peer-review"}
SELECT_WORK = "id,doi,display_name,publication_year,authorships,cited_by_count,referenced_works,is_retracted,type"


@dataclass
class Work:
    id: str  # "W123"
    title: str
    year: int | None
    authors: list[str]
    doi: str | None
    cited_by: int = 0
    references: list[str] = field(default_factory=list)  # "W..." ids
    retracted: bool = False
    type: str = ""

    @property
    def url(self) -> str:
        return f"https://doi.org/{self.doi}" if self.doi else f"https://openalex.org/{self.id}"

    def short(self) -> str:
        who = ""
        if self.authors:
            first = self.authors[0]
            family = first.split(",")[0] if "," in first else (first.split() or [""])[-1]
            who = family + (" et al." if len(self.authors) > 1 else "")
        bits = ", ".join(b for b in (who, str(self.year) if self.year else "") if b)
        return f"“{self.title}” ({bits})" if bits else f"“{self.title}”"


@dataclass
class Suggestion:
    work: Work
    cocited: int  # how many of your references cite it
    coupled: int  # how many of your references it cites
    out_of: int  # references found in OpenAlex
    score: float

    def reason(self) -> str:
        parts = []
        if self.cocited:
            parts.append(f"cited by {self.cocited} of your {self.out_of} references")
        if self.coupled:
            parts.append(f"cites {self.coupled} of them")
        return " and ".join(parts)


def _wid(url: str | None) -> str:
    return (url or "").rsplit("/", 1)[-1]


def parse_works(resp: Response) -> list[Work]:
    try:
        data = json.loads(resp.body)
    except (ValueError, TypeError):
        return []
    out = []
    for it in (data or {}).get("results") or []:
        if not it.get("id") or not it.get("display_name"):
            continue
        out.append(
            Work(
                id=_wid(it["id"]),
                title=re.sub(r"\s+", " ", it["display_name"]).strip(),
                year=it.get("publication_year"),
                authors=[((a.get("author") or {}).get("display_name") or "") for a in it.get("authorships") or []],
                doi=(it.get("doi") or "").replace("https://doi.org/", "").lower() or None,
                cited_by=it.get("cited_by_count") or 0,
                references=[_wid(r) for r in it.get("referenced_works") or []],
                retracted=bool(it.get("is_retracted")),
                type=it.get("type") or "",
            )
        )
    return out


def _params(s: Settings, p: dict) -> str:
    if s.openalex_api_key:
        p["api_key"] = s.openalex_api_key
    elif s.contact:
        p["mailto"] = s.contact
    return urlencode(p)


def resolve_requests(dois: list[str], openalex_ids: list[str], s: Settings) -> list[Request]:
    out = []
    for key, values in (("doi", dois), ("openalex", openalex_ids)):
        uniq = list(dict.fromkeys(v for v in values if v))
        for i in range(0, len(uniq), BATCH):
            chunk = uniq[i : i + BATCH]
            q = _params(s, {"filter": f"{key}:" + "|".join(chunk), "select": SELECT_WORK, "per_page": len(chunk)})
            out.append(Request("OpenAlex", OA + q, 0.2))
    return out


def citing_request(seeds: list[str], s: Settings) -> Request:
    q = _params(s, {"filter": "cites:" + "|".join(seeds), "select": SELECT_WORK, "per_page": CITING_PAGE})
    return Request("OpenAlex", OA + q, 0.2)


def identifiers(ref: Reference, record_doi: str | None, record_url: str | None) -> tuple[str | None, str | None]:
    """(DOI, OpenAlex id) to look a reference up by; arXiv IDs become arXiv DOIs."""
    doi = ref.doi or record_doi
    if not doi and ref.arxiv:
        doi = f"10.48550/arxiv.{ref.arxiv.lower()}"
    oa = _wid(record_url) if record_url and "openalex.org/" in record_url else None
    return doi, oa


def score(
    mine: list[Work], citing: list[Work], refs: list[Reference], top: int = 5, weights: tuple[float, float] = (1.0, 0.6)
) -> list[Suggestion]:
    """Rank papers that are not cited yet by co-citation and coupling with the cited ones."""
    own = {w.id for w in mine}
    n = len(own)
    if n < 5:
        return []
    cocite: Counter[str] = Counter()
    for w in mine:
        for r in set(w.references):
            if r not in own:
                cocite[r] += 1
    coupled: dict[str, tuple[int, Work]] = {}
    for w in citing:
        if w.id in own:
            continue
        k = len(own.intersection(w.references))
        coupled[w.id] = (k, w)
    need = max(3, math.ceil(0.08 * n))
    cands: dict[str, tuple[int, int]] = {}
    for wid, c in cocite.items():
        if c >= need and weights[0]:
            cands[wid] = (c, coupled.get(wid, (0, None))[0])
    for wid, (k, _) in coupled.items():
        # a paper that cites most of your references is probably your own paper (or an earlier version of it)
        if need <= k < 0.6 * n and weights[1]:
            cands[wid] = (cocite.get(wid, 0), k)
    out = []
    for wid, (c, k) in cands.items():
        out.append(Suggestion(Work(wid, "", None, [], None), c, k, n, (weights[0] * c + weights[1] * k) / n))
    out.sort(key=lambda x: -x.score)
    return out[: top * 4]  # titles are needed before the final cut (versions of cited papers drop out)


def finish(cands: list[Suggestion], works: dict[str, Work], refs: list[Reference], top: int = 5) -> list[Suggestion]:
    out: list[Suggestion] = []
    seen_titles: list[str] = []
    for sug in cands:
        w = works.get(sug.work.id)
        if not w or not w.title or w.type in SKIP_TYPES:
            continue
        t = norm(w.title)
        if len(t.split()) < 2 or t in seen_titles:
            continue
        # an arXiv and a published version of a cited paper are two works in OpenAlex
        if any(title_similarity(w.title, r) >= TITLE_MATCH for r in refs if r.title or r.raw):
            continue
        seen_titles.append(t)
        sug.work = w
        out.append(sug)
        if len(out) >= top:
            break
    return out


@dataclass
class RelatedReport:
    resolved: int = 0
    suggestions: list[Suggestion] = field(default_factory=list)
    retracted: list[Work] = field(default_factory=list)  # references OpenAlex marks as retracted
    reached: bool = False


def related_work(
    keys: list[tuple[str | None, str | None]], refs: list[Reference], s: Settings, top: int = 5
) -> Generator[Request, Response, RelatedReport]:
    """keys: (DOI, OpenAlex id) for each reference that was found. Yields OpenAlex requests."""
    rep = RelatedReport()
    mine: dict[str, Work] = {}
    dois = [d for d, o in keys if d and not o]
    oas = [o for _, o in keys if o]
    for req in resolve_requests(dois, oas, s):
        resp = yield req
        if resp.status == 200:
            rep.reached = True
            for w in parse_works(resp):
                mine[w.id] = w
    rep.resolved = len(mine)
    rep.retracted = [w for w in mine.values() if w.retracted]
    if len(mine) < 5:
        return rep
    seeds = sorted((w for w in mine.values() if w.cited_by < GENERIC_CITES), key=lambda w: w.cited_by)[:MAX_CITING_SEEDS]
    citing: list[Work] = []
    if len(seeds) >= 3:
        resp = yield citing_request([w.id for w in seeds], s)
        if resp.status == 200:
            citing = parse_works(resp)
    cands = score(list(mine.values()), citing, refs, top)
    known = {w.id: w for w in citing}
    missing = [c.work.id for c in cands if c.work.id not in known]
    for req in resolve_requests([], missing, s):
        resp = yield req
        if resp.status == 200:
            for w in parse_works(resp):
                known[w.id] = w
    rep.suggestions = finish(cands, known, refs, top)
    return rep
