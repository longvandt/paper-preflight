"""Bibliographic databases: how to ask each one about a reference, and how to read its answer.

Each source only builds request URLs and parses response bodies; it never does I/O. That keeps the lookup logic
the same for the command line (urllib) and the browser demo (JavaScript fetch).
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from urllib.parse import quote, urlencode

from .match import Record


@dataclass
class Request:
    source: str
    url: str
    interval: float  # minimum seconds between two requests to this source
    headers: dict[str, str] = field(default_factory=dict)

    @property
    def host(self) -> str:
        return self.url.split("/")[2]


@dataclass
class Response:
    status: int  # HTTP status; 0 when the request failed (network error, CORS, timeout)
    body: str = ""
    error: str | None = None


@dataclass
class Settings:
    """Options for online lookups. Nothing personal is sent unless the user puts it here."""

    contact: str | None = None  # an email for Crossref's and OpenAlex's "polite" pools, only if the user gives one
    s2_api_key: str | None = None
    openalex_api_key: str | None = None
    sources: tuple[str, ...] = ("crossref", "dblp", "semanticscholar", "openalex", "arxiv")
    browser: bool = False  # only use sources that allow cross-origin requests
    retractions: bool = True  # check found references for retraction notices (CITE006, CITE007)
    related: bool = True  # suggest related work from the citation graph (CITE008)
    related_top: int = 5


def _get_json(body: str):
    try:
        return json.loads(body)
    except (ValueError, TypeError):
        return None


def _year(v) -> int | None:
    try:
        y = int(str(v)[:4])
    except (TypeError, ValueError):
        return None
    return y if 1800 < y < 2100 else None


# --------------------------------------------------------------------------- Crossref


class Crossref:
    name = "Crossref"
    key = "crossref"
    cors = True
    _select = "DOI,title,author,issued,type"

    def __init__(self, s: Settings):
        self.s = s
        # 1 request per second for the public pool (what its x-rate-limit headers said in December 2026); faster
        # only when the user gives a contact email, which moves requests to the polite pool.
        self.interval = 0.25 if s.contact else 1.0

    def _params(self, extra: dict) -> str:
        p = dict(extra)
        if self.s.contact:
            p["mailto"] = self.s.contact
        return urlencode(p)

    def by_doi(self, doi: str) -> Request:
        url = f"https://api.crossref.org/works/{quote(doi, safe='/:;()')}"
        if self.s.contact:
            url += "?" + self._params({})
        return Request(self.name, url, self.interval)

    def search(self, ref) -> Request | None:
        q = ref.query_text()
        if len(q) < 10:
            return None
        return Request(
            self.name,
            "https://api.crossref.org/works?" + self._params({"query.bibliographic": q, "rows": 3, "select": self._select}),
            self.interval,
        )

    def parse(self, resp: Response) -> list[Record]:
        data = _get_json(resp.body)
        if not isinstance(data, dict):
            return []
        msg = data.get("message") or {}
        items = msg.get("items") if "items" in msg else [msg]
        out = []
        for it in items or []:
            titles = it.get("title") or []
            if not titles:
                continue
            authors = [
                " ".join(x for x in (a.get("given"), a.get("family") or a.get("name")) if x) for a in it.get("author") or []
            ]
            year = None
            parts = (it.get("issued") or {}).get("date-parts") or [[None]]
            if parts and parts[0]:
                year = _year(parts[0][0])
            doi = (it.get("DOI") or "").lower() or None
            out.append(Record(self.name, titles[0], authors, year, doi, f"https://doi.org/{doi}" if doi else None))
        return out


# --------------------------------------------------------------------------- DOI registry


class DoiRegistry:
    """doi.org's handle API: says whether a DOI exists at all, whichever agency (Crossref, DataCite, ...) issued it."""

    name = "doi.org"
    key = "doi"
    cors = True
    interval = 0.5

    def exists(self, doi: str) -> Request:
        return Request(self.name, f"https://doi.org/api/handles/{quote(doi, safe='/:;()')}", self.interval)


# --------------------------------------------------------------------------- DBLP


class Dblp:
    name = "DBLP"
    key = "dblp"
    cors = False  # no CORS headers seen from a browser in December 2026
    interval = 1.0

    def __init__(self, s: Settings):
        self.s = s

    def search(self, ref) -> Request | None:
        if not ref.title:
            return None
        q = re.sub(r"[^\w\s\-]", " ", ref.title)
        return Request(
            self.name, "https://dblp.org/search/publ/api?" + urlencode({"q": q, "format": "json", "h": 5}), self.interval
        )

    def parse(self, resp: Response) -> list[Record]:
        data = _get_json(resp.body)
        if not isinstance(data, dict):
            return []
        hits = ((data.get("result") or {}).get("hits") or {}).get("hit") or []
        out = []
        for h in hits:
            info = h.get("info") or {}
            authors = (info.get("authors") or {}).get("author") or []
            if isinstance(authors, dict):
                authors = [authors]
            names = [a.get("text", "") if isinstance(a, dict) else str(a) for a in authors]
            title = re.sub(r"\.$", "", info.get("title") or "")
            if title:
                doi = (info.get("doi") or "").lower() or None
                out.append(Record(self.name, title, names, _year(info.get("year")), doi, info.get("url")))
        return out


# --------------------------------------------------------------------------- Semantic Scholar


class SemanticScholar:
    name = "Semantic Scholar"
    key = "semanticscholar"
    cors = True
    _fields = "title,authors,year,externalIds"

    def __init__(self, s: Settings):
        self.s = s
        # The keyless pool is shared by everyone and often answers 429; a key gives 1 request per second.
        self.interval = 1.1

    def _headers(self) -> dict[str, str]:
        return {"x-api-key": self.s.s2_api_key} if self.s.s2_api_key else {}

    def search(self, ref) -> Request | None:
        if not ref.title:
            return None
        url = "https://api.semanticscholar.org/graph/v1/paper/search/match?" + urlencode(
            {"query": ref.title, "fields": self._fields}
        )
        return Request(self.name, url, self.interval, self._headers())

    def by_arxiv(self, arxiv_id: str) -> Request:
        return Request(
            self.name,
            f"https://api.semanticscholar.org/graph/v1/paper/arXiv:{arxiv_id}?fields={self._fields}",
            self.interval,
            self._headers(),
        )

    def parse(self, resp: Response) -> list[Record]:
        data = _get_json(resp.body)
        if not isinstance(data, dict):
            return []
        items = data.get("data") if "data" in data else [data]
        out = []
        for it in items or []:
            if not it.get("title"):
                continue
            ext = it.get("externalIds") or {}
            doi = (ext.get("DOI") or "").lower() or None
            names = [a.get("name", "") for a in it.get("authors") or []]
            url = f"https://www.semanticscholar.org/paper/{it['paperId']}" if it.get("paperId") else None
            out.append(Record(self.name, it["title"], names, _year(it.get("year")), doi, url))
        return out


# --------------------------------------------------------------------------- OpenAlex


class OpenAlex:
    name = "OpenAlex"
    key = "openalex"
    cors = True
    interval = 0.2

    def __init__(self, s: Settings):
        self.s = s

    def search(self, ref) -> Request | None:
        if not ref.title:
            return None
        title = re.sub(r"[,:|()\[\]!\"]", " ", ref.title)
        params = {"filter": f"title.search:{title}", "per_page": 3, "select": "id,doi,display_name,publication_year,authorships"}
        if self.s.openalex_api_key:
            params["api_key"] = self.s.openalex_api_key
        elif self.s.contact:
            params["mailto"] = self.s.contact
        return Request(self.name, "https://api.openalex.org/works?" + urlencode(params), self.interval)

    def parse(self, resp: Response) -> list[Record]:
        data = _get_json(resp.body)
        if not isinstance(data, dict):
            return []
        out = []
        for it in data.get("results") or []:
            if not it.get("display_name"):
                continue
            names = [((a.get("author") or {}).get("display_name") or "") for a in it.get("authorships") or []]
            doi = (it.get("doi") or "").replace("https://doi.org/", "").lower() or None
            out.append(Record(self.name, it["display_name"], names, _year(it.get("publication_year")), doi, it.get("id")))
        return out


# --------------------------------------------------------------------------- arXiv

_ATOM = "{http://www.w3.org/2005/Atom}"


class Arxiv:
    name = "arXiv"
    key = "arxiv"
    cors = False  # export.arxiv.org sends no CORS headers, so the browser demo cannot call it
    interval = 3.0  # arXiv asks for at most one request every three seconds

    def __init__(self, s: Settings):
        self.s = s

    def by_id(self, arxiv_id: str) -> Request:
        return Request(self.name, "https://export.arxiv.org/api/query?" + urlencode({"id_list": arxiv_id}), self.interval)

    def search(self, ref) -> Request | None:
        if not ref.title:
            return None
        words = re.findall(r"[A-Za-z0-9]+", ref.title)[:12]
        if len(words) < 2:
            return None
        q = " AND ".join(f"ti:{w}" for w in words)
        return Request(
            self.name, "https://export.arxiv.org/api/query?" + urlencode({"search_query": q, "max_results": 3}), self.interval
        )

    def parse(self, resp: Response) -> list[Record]:
        try:
            root = ET.fromstring(resp.body)
        except ET.ParseError:
            return []
        out = []
        for e in root.findall(f"{_ATOM}entry"):
            title = re.sub(r"\s+", " ", (e.findtext(f"{_ATOM}title") or "")).strip()
            link = e.findtext(f"{_ATOM}id") or ""
            if not title or title == "Error" or "/api/errors" in link:
                continue
            names = [a.findtext(f"{_ATOM}name") or "" for a in e.findall(f"{_ATOM}author")]
            out.append(Record(self.name, title, names, _year(e.findtext(f"{_ATOM}published")), None, link))
        return out


def settings_from(
    contact: str | None = None, sources: list[str] | tuple[str, ...] | None = None, browser: bool = False
) -> Settings:
    """Settings from blindlint.toml values plus the environment (BLINDLINT_CONTACT, SEMANTIC_SCHOLAR_API_KEY, OPENALEX_API_KEY)."""
    import os

    s = Settings(
        contact=contact or os.environ.get("BLINDLINT_CONTACT") or None,
        s2_api_key=os.environ.get("SEMANTIC_SCHOLAR_API_KEY") or None,
        openalex_api_key=os.environ.get("OPENALEX_API_KEY") or None,
        browser=browser,
    )
    if sources:
        s.sources = tuple(sources)
    return s


def build_sources(s: Settings) -> dict:
    all_sources = {
        "crossref": Crossref(s),
        "dblp": Dblp(s),
        "semanticscholar": SemanticScholar(s),
        "openalex": OpenAlex(s),
        "arxiv": Arxiv(s),
    }
    return {k: v for k, v in all_sources.items() if k in s.sources and (v.cors or not s.browser)}


SOURCE_KEYS = ("crossref", "dblp", "semanticscholar", "openalex", "arxiv")
