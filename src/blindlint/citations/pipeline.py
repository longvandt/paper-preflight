"""All online reference checks in one generator: look every reference up, then check the found ones for
retractions, then suggest related work from the citation graph.

Like `lookup()`, it only yields HTTP requests and receives responses, so the command line (urllib) and the browser
demo (JavaScript fetch) run exactly the same logic.
"""

from __future__ import annotations

from collections.abc import Callable, Generator
from dataclasses import dataclass, field

from . import related as rel
from . import retractions
from .refs import Reference, should_check
from .related import RelatedReport
from .retractions import Notice
from .sources import Request, Response, Settings
from .verify import BAD_ID, SKIPPED, VERIFIED, WRONG_ID, YEAR, Result, lookup


@dataclass
class Progress:
    step: str = "lookup"  # "lookup", "retractions", "related"
    i: int = 0
    n: int = 0
    label: str = ""


@dataclass
class CitationReport:
    results: list[Result] = field(default_factory=list)
    notices: list[tuple[Reference, Notice]] = field(default_factory=list)
    retractions_checked: int = 0  # references whose DOI was checked for notices
    retractions_unchecked: int = 0  # DOIs whose batch Crossref did not answer
    related: RelatedReport | None = None


def _found_ids(r: Result) -> tuple[str | None, str | None]:
    """(DOI, OpenAlex id) of the paper a reference turned out to be; (None, None) if it was not found."""
    if r.status in (VERIFIED, YEAR) and r.match:
        return rel.identifiers(r.ref, r.match.record.doi, r.match.record.url)
    if r.status not in (BAD_ID, WRONG_ID, SKIPPED) and (r.ref.doi or r.ref.arxiv):
        return rel.identifiers(r.ref, None, None)
    return None, None


def pipeline(
    refs: list[Reference], s: Settings, progress: Progress | None = None
) -> Generator[Request, Response, CitationReport]:
    p = progress or Progress()
    rep = CitationReport()
    todo = [r for r in refs if should_check(r)]
    rep.results.extend(Result(r, SKIPPED) for r in refs if not should_check(r))
    p.n = len(todo)
    for i, ref in enumerate(todo, start=1):
        p.i, p.label = i, ref.label
        gen = lookup(ref, s)
        resp = None
        try:
            while True:
                req = gen.send(resp)
                resp = yield req
        except StopIteration as stop:
            rep.results.append(stop.value)

    found = [(r.ref, *_found_ids(r)) for r in rep.results]
    found = [(ref, doi, oa) for ref, doi, oa in found if doi or oa]

    if s.retractions:
        p.step, p.label = "retractions", "checking for retractions"
        by_doi: dict[str, Reference] = {}
        for ref, doi, _ in found:
            if doi and not doi.startswith("10.48550/"):  # arXiv DOIs carry no retraction notices
                by_doi.setdefault(doi.lower(), ref)
        rep.retractions_checked = len(by_doi)
        for req in retractions.requests(list(by_doi), s):
            resp = yield req
            if resp.status != 200:
                rep.retractions_unchecked += req.url.count("doi%3A")
            else:
                for n in retractions.parse(resp):
                    if n.doi in by_doi:
                        rep.notices.append((by_doi[n.doi], n))

    if s.related and "openalex" in s.sources:
        p.step, p.label = "related", "looking for related work"
        keys = [(doi, oa) for _, doi, oa in found]
        rep.related = yield from rel.related_work(keys, refs, s, s.related_top)
        # OpenAlex also marks retracted works (from Retraction Watch); catch ones whose DOI Crossref does not hold
        flagged = {n.doi for _, n in rep.notices}
        for w in rep.related.retracted:
            if w.doi and w.doi in flagged:
                continue
            for ref, doi, oa in found:
                if (w.doi and doi and w.doi == doi.lower()) or oa == w.id:
                    rep.notices.append((ref, Notice(w.doi or w.id, "retraction", None, None, "OpenAlex", w.title)))
                    break
    return rep


def run_pipeline(
    refs: list[Reference],
    s: Settings,
    fetch: Callable[[Request], Response],
    on_progress: Callable[[Progress], None] | None = None,
) -> CitationReport:
    p = Progress()
    gen = pipeline(refs, s, p)
    resp = None
    last = None
    try:
        while True:
            req = gen.send(resp)
            if on_progress and (p.step, p.i) != last:
                last = (p.step, p.i)
                on_progress(p)
            resp = fetch(req)
    except StopIteration as stop:
        return stop.value
