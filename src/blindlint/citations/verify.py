"""Look each reference up and decide: verified, not found, mismatched, or a DOI/arXiv ID that does not exist.

`lookup()` is a generator: it yields the HTTP requests it needs and receives the responses. `check_references()`
drives it with urllib for the command line; the browser demo drives the same generator from JavaScript.
"""

from __future__ import annotations

from collections.abc import Callable, Generator
from dataclasses import dataclass, field

from .match import TITLE_CLOSE, Match, compare
from .refs import Reference
from .sources import Arxiv, Crossref, DoiRegistry, Request, Response, SemanticScholar, Settings, build_sources

VERIFIED = "verified"
NOT_FOUND = "not_found"  # no database has a paper with this title
BAD_ID = "bad_id"  # the DOI or arXiv ID does not exist
WRONG_ID = "wrong_id"  # the DOI or arXiv ID exists but belongs to a different paper
AUTHORS = "authors"  # the title exists, but with none of these authors
YEAR = "year"  # title and authors match, the year is off by more than one
UNCHECKED = "unchecked"  # every source failed (offline, rate limited)
SKIPPED = "skipped"  # web pages, software, entries without a title


@dataclass
class Result:
    ref: Reference
    status: str
    match: Match | None = None
    detail: str = ""
    reached: list[str] = field(default_factory=list)  # sources that answered
    failed: list[str] = field(default_factory=list)  # sources that could not be reached


Lookup = Generator[Request, Response, Result]


def lookup(ref: Reference, settings: Settings) -> Lookup:
    sources = build_sources(settings)
    reached: list[str] = []
    failed: list[str] = []
    matches: list[Match] = []

    def note(src: str, resp: Response) -> bool:
        ok = resp.status in (200, 404)
        if ok and src not in reached:
            reached.append(src)
        if not ok and src not in failed:
            failed.append(src)
        return ok

    def result(status: str, match: Match | None = None, detail: str = "") -> Result:
        return Result(ref, status, match, detail, reached, [f for f in failed if f not in reached])

    # 1. A DOI is checked first: doi.org says whether it exists at all (any agency), then Crossref says what it is.
    if ref.doi:
        reg = DoiRegistry()
        r0 = yield reg.exists(ref.doi)
        note(reg.name, r0)
        if r0.status == 404:
            return result(BAD_ID, None, f"DOI {ref.doi} is not registered anywhere")
        cr = sources.get("crossref") or Crossref(settings)
        resp = yield cr.by_doi(ref.doi)
        note(cr.name, resp)
        if resp.status == 200:
            for rec in cr.parse(resp):
                m = compare(ref, rec)
                if m.good:
                    return result(VERIFIED, m)
                if m.title < TITLE_CLOSE and (ref.title or len(ref.raw) > 40):
                    return result(WRONG_ID, m, f"DOI {ref.doi} is registered for a different work")
                matches.append(m)

    # 2. An arXiv ID must exist and point to this paper.
    if ref.arxiv:
        if "arxiv" in sources:
            src = sources["arxiv"]
            resp = yield src.by_id(ref.arxiv)
            note(src.name, resp)
            if resp.status == 200:
                recs = src.parse(resp)
                if not recs:  # confirm with the DOI that arXiv registers for every paper before calling it fake
                    reg = DoiRegistry()
                    r2 = yield reg.exists(f"10.48550/arXiv.{ref.arxiv}")
                    note(reg.name, r2)
                    if r2.status == 404:
                        return result(BAD_ID, None, f"arXiv:{ref.arxiv} does not exist")
                for rec in recs[:1]:
                    m = compare(ref, rec)
                    if m.good:
                        return result(VERIFIED, m)
                    if m.title < TITLE_CLOSE and (ref.title or len(ref.raw) > 40):
                        return result(WRONG_ID, m, f"arXiv:{ref.arxiv} is a different paper")
                    matches.append(m)
        else:  # browser: ask Semantic Scholar for metadata, and doi.org whether the arXiv DOI exists
            s2 = sources.get("semanticscholar") or SemanticScholar(settings)
            resp = yield s2.by_arxiv(ref.arxiv)
            note(s2.name, resp)
            recs = s2.parse(resp) if resp.status == 200 else []
            if recs:
                m = compare(ref, recs[0])
                if m.good:
                    return result(VERIFIED, m)
                if m.title < TITLE_CLOSE and (ref.title or len(ref.raw) > 40):
                    return result(WRONG_ID, m, f"arXiv:{ref.arxiv} is a different paper")
                matches.append(m)
            elif resp.status == 404 and "." in ref.arxiv:
                reg = DoiRegistry()
                r2 = yield reg.exists(f"10.48550/arXiv.{ref.arxiv}")
                note(reg.name, r2)
                if r2.status == 404:
                    return result(BAD_ID, None, f"arXiv:{ref.arxiv} does not exist")

    # 3. Search by title (or the whole citation) until one source has a record that agrees.
    for src in sources.values():
        req = src.search(ref)
        if req is None:
            continue
        resp = yield req
        if not note(src.name, resp) or resp.status != 200:
            continue
        for rec in src.parse(resp):
            m = compare(ref, rec)
            if m.good:
                return result(VERIFIED, m)
            matches.append(m)

    titled = [m for m in matches if m.title_ok]
    if titled:
        with_authors = [m for m in titled if m.authors_ok is not False]
        if not with_authors:
            best = max(titled, key=lambda m: m.title)
            return result(AUTHORS, best, "a paper with this title exists, but with none of these authors")
        best = max(with_authors, key=lambda m: m.title)
        return result(YEAR, best, f"the matching paper is from {best.record.year}, the reference says {ref.year}")
    if not reached:
        return result(UNCHECKED, None, "no database could be reached")
    return result(NOT_FOUND, max(matches, key=lambda m: m.title) if matches else None)


def run_lookup(gen: Lookup, fetch: Callable[[Request], Response]) -> Result:
    resp = None
    try:
        while True:
            req = gen.send(resp)
            resp = fetch(req)
    except StopIteration as stop:
        return stop.value


def check_references(
    refs: list[Reference],
    settings: Settings,
    fetch: Callable[[Request], Response],
    progress: Callable[[int, int, Reference], None] | None = None,
) -> list[Result]:
    from .refs import should_check

    out = []
    todo = [r for r in refs if should_check(r)]
    out.extend(Result(r, SKIPPED) for r in refs if not should_check(r))
    for i, ref in enumerate(todo, start=1):
        if progress:
            progress(i, len(todo), ref)
        out.append(run_lookup(lookup(ref, settings), fetch))
    return out


__all__ = ["Arxiv", "Result", "check_references", "lookup", "run_lookup"]
