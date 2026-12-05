"""Retracted references (CITE006/007), missing related work (CITE008) and self-citation (CITE009). No network."""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from blindlint import api
from blindlint.citations import related as R
from blindlint.citations import retractions
from blindlint.citations.pipeline import run_pipeline
from blindlint.citations.refs import Reference, references_for
from blindlint.citations.selfcite import names_from_identity, parse_name, self_citations
from blindlint.citations.sources import Request, Response, Settings
from blindlint.engine import check_document
from blindlint.model import Document, Location
from blindlint.registry import Context

# --------------------------------------------------------------------------- a small world of papers

# Six cited papers (W1-W6, DOIs 10.1/p1..p6), all citing a classic the paper forgot (W90) and a version of
# themselves (W91, same title as p1). W80 cites three of them: recent related work. W99 cites all six: the paper
# itself on arXiv. p2 was retracted; p3 carries an expression of concern.
TITLES = {f"W{i}": f"Topic paper number {i} on sparse widgets" for i in range(1, 7)}
TITLES.update(
    {
        "W90": "A classic theory of sparse widgets",
        "W91": TITLES["W1"],
        "W80": "Recent advances in sparse widgets",
        "W99": "Our own paper on sparse widgets",
        "W50": "An unrelated popular paper",
    }
)


def work(wid, refs=(), doi=None, cited_by=10, retracted=False):
    return {
        "id": f"https://openalex.org/{wid}",
        "doi": f"https://doi.org/{doi}" if doi else None,
        "display_name": TITLES[wid],
        "publication_year": 2020,
        "authorships": [{"author": {"display_name": "Ada Lovelace"}}, {"author": {"display_name": "Alan Turing"}}],
        "cited_by_count": cited_by,
        "referenced_works": [f"https://openalex.org/{r}" for r in refs],
        "is_retracted": retracted,
        "type": "article",
    }


MINE = {f"10.1/p{i}": work(f"W{i}", ["W90", "W91", "W50"] if i <= 4 else ["W90", "W91"], f"10.1/p{i}") for i in range(1, 7)}
OTHERS = {
    "W90": work("W90", doi="10.1/classic", cited_by=900),
    "W91": work("W91", cited_by=5),
    "W50": work("W50", cited_by=99999),
}
CITING = [work("W80", ["W1", "W2", "W3"]), work("W99", [f"W{i}" for i in range(1, 7)])]


def cr_item(doi, title, updates=()):
    return {"DOI": doi, "title": [title], "updated-by": list(updates)}


class FakeGraph:
    def __init__(self):
        self.urls = []

    def __call__(self, req: Request) -> Response:
        self.urls.append(req.url)
        u = urlparse(req.url)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.netloc == "api.crossref.org" and u.path == "/works/" + u.path.split("/works/")[-1] and "/works/" in u.path:
            doi = u.path.split("/works/")[1]
            i = doi[-1]
            return Response(200, json.dumps({"message": {"DOI": doi, "title": [TITLES[f"W{i}"]], "author": []}}))
        if u.netloc == "api.crossref.org" and q.get("filter", "").startswith("doi:"):
            dois = [d.split(":", 1)[1] for d in q["filter"].split(",")]
            items = []
            for d in dois:
                ups = []
                if d == "10.1/p2":
                    ups = [
                        {"DOI": "10.1/fix", "type": "correction", "source": "publisher"},
                        {
                            "DOI": "10.1/notice",
                            "type": "retraction",
                            "source": "retraction-watch",
                            "updated": {"date-parts": [[2023, 5, 1]]},
                        },
                    ]
                if d == "10.1/p3":
                    ups = [{"DOI": "10.1/eoc", "type": "expression_of_concern", "source": "publisher"}]
                items.append(cr_item(d, "x", ups))
            return Response(200, json.dumps({"message": {"items": items}}))
        if "doi.org/api/handles" in req.url:
            return Response(200, "{}")
        if u.netloc == "api.openalex.org" and "filter" in q:
            key, _, vals = q["filter"].partition(":")
            vals = vals.split("|")
            if key == "doi":
                return Response(200, json.dumps({"results": [MINE[v] for v in vals if v in MINE]}))
            if key == "openalex":
                return Response(200, json.dumps({"results": [OTHERS.get(v) or work(v) for v in vals if v in TITLES]}))
            if key == "cites":
                return Response(200, json.dumps({"results": CITING}))
        return Response(404, "")


def refs():
    out = []
    for i in range(1, 7):
        out.append(
            Reference(
                raw=TITLES[f"W{i}"],
                location=Location("refs.bib", line=i),
                label=f"p{i}",
                title=TITLES[f"W{i}"],
                authors=["Lovelace"],
                year=2020,
                doi=f"10.1/p{i}",
                kind="article",
            )
        )
    return out


# --------------------------------------------------------------------------- pipeline


def test_pipeline_finds_retractions_and_related_work():
    web = FakeGraph()
    rep = run_pipeline(refs(), Settings(sources=("crossref", "openalex")), web)
    kinds = {r.label: n.kind for r, n in rep.notices}
    assert kinds == {"p2": "retraction", "p3": "expression_of_concern"}
    assert rep.retractions_checked == 6
    titles = [s.work.title for s in rep.related.suggestions]
    # W90: cited by all six; W80: cites three. W91 is a version of p1 and W99 cites everything (the paper itself).
    assert titles[0] == TITLES["W90"] and TITLES["W80"] in titles
    assert TITLES["W99"] not in titles and TITLES["W91"] not in titles
    s90 = rep.related.suggestions[0]
    assert s90.cocited == 6 and s90.reason() == "cited by 6 of your 6 references"
    # generic papers are not used as seeds for the citing-papers query
    cites = [u for u in web.urls if "cites%3A" in u or "cites:" in u]
    assert len(cites) == 1


def test_switches_turn_the_extra_requests_off():
    web = FakeGraph()
    rep = run_pipeline(refs(), Settings(sources=("crossref",), retractions=False, related=False), web)
    assert not rep.notices and rep.related is None
    assert not any("filter=doi" in u or "openalex" in u for u in web.urls)


def test_too_few_found_references_make_no_suggestions():
    rep = run_pipeline(refs()[:3], Settings(sources=("crossref", "openalex")), FakeGraph())
    assert rep.related is not None and rep.related.suggestions == []


def test_retraction_requests_are_batched():
    reqs = retractions.requests([f"10.1/x{i}" for i in range(95)] + ["10.1/X1"], Settings())
    assert len(reqs) == 3 and all("select=DOI" in r.url for r in reqs)
    assert "mailto" not in reqs[0].url
    assert "mailto=me%40example.org" in retractions.requests(["10.1/a"], Settings(contact="me@example.org"))[0].url


def test_openalex_marks_retractions_crossref_does_not_know():
    global MINE
    saved = MINE["10.1/p5"]
    MINE["10.1/p5"] = work("W5", ["W90"], "10.1/p5", retracted=True)
    try:
        rep = run_pipeline(refs(), Settings(sources=("crossref", "openalex")), FakeGraph())
    finally:
        MINE["10.1/p5"] = saved
    by = {r.label: n for r, n in rep.notices}
    assert by["p5"].source == "OpenAlex" and by["p5"].retracted


# --------------------------------------------------------------------------- rules and the browser session

BIB = "\n".join(
    f"@article{{p{i},\n  title = {{{TITLES[f'W{i}']}}},\n  author = {{Lovelace, Ada}},\n  year = {{2020}},\n"
    f"  doi = {{10.1/p{i}}}\n}}"
    for i in range(1, 7)
)


def test_rules_report_retractions_and_suggestions(tmp_path):
    bib = tmp_path / "refs.bib"
    bib.write_text(BIB)
    ctx = Context(online=True, citations=Settings(sources=("crossref", "openalex")), fetch=FakeGraph())
    fs = check_document(bib, ctx)
    by = {}
    for f in fs:
        by.setdefault(f.rule_id, []).append(f)
    assert len(by["CITE006"]) == 1 and "retracted" in by["CITE006"][0].message
    assert "2023" in by["CITE006"][0].message and "Retraction Watch" in by["CITE006"][0].message
    assert "https://doi.org/10.1/notice" in by["CITE006"][0].message
    assert by["CITE006"][0].location.where == "@article{p2}"
    assert len(by["CITE007"]) == 1 and "expression of concern" in by["CITE007"][0].message
    assert any("A classic theory" in f.message and f.snippet == "https://doi.org/10.1/classic" for f in by["CITE008"])
    # ignoring CITE008 on the command line also skips its requests
    assert "CITE008" not in {f.rule_id for f in check_document(bib, ctx, {"CITE008"})}


def test_browser_session_runs_all_steps(tmp_path):
    path = tmp_path / "upload"
    path.write_text(BIB)
    sess = api.citation_session(str(path), "refs.bib")
    web = FakeGraph()
    steps = set()
    while True:
        step = json.loads(sess.next())
        if step.get("done"):
            break
        steps.add(step["step"])
        resp = web(Request(step["source"], step["url"], step["interval"]))
        sess.feed(resp.status, resp.body)
    assert steps == {"lookup", "retractions", "related"}
    rules = {f["rule"] for f in step["findings"]}
    assert {"CITE005", "CITE006", "CITE007", "CITE008"} <= rules


def test_cli_shows_suggestions_without_show_info(tmp_path, monkeypatch, capsys):
    from blindlint.cli import main

    bib = tmp_path / "refs.bib"
    bib.write_text(BIB)
    monkeypatch.chdir(tmp_path)

    class Client:
        def __init__(self, contact=None, cache_dir=None):
            self.get = FakeGraph()

    monkeypatch.setattr("blindlint.citations.http.HttpClient", Client)
    main(["check", str(bib), "--online", "--no-cache", "--format", "json"])
    rules = [f["rule"] for f in json.loads(capsys.readouterr().out)["files"][str(bib)]]
    assert "CITE008" in rules and "CITE005" not in rules  # other notes stay hidden


# --------------------------------------------------------------------------- self-citation


def test_parse_name_keeps_people_and_drops_the_rest():
    assert names_from_identity(["Jane Doe", "Example University", "janedoe", "Doe, Jane", "Google DeepMind"]) == [
        parse_name("Jane Doe")
    ]
    assert parse_name("Ludwig van Beethoven").family == "van Beethoven"
    assert parse_name("Jane Q. Doe").given == "Jane"


def _ref(text):
    return Reference(raw=text, location=Location("p.pdf", page=9), label=text[:10])


def test_name_forms_in_reference_lists():
    names = names_from_identity(["Jane Doe", "Wei Zhang", "Ludwig van Beethoven"])
    yes = [
        "J. Doe and A. Smith. A title. 2020.",
        "Doe, J., & Smith, A. (2020). A title.",
        "Jane Q. Doe. 2021. Another title.",
        "Doe J, Smith A. A title. Nature. 2020",
        "Smith, A. and Doe, Jane. 2019. T.",
        "L. van Beethoven. 1800. Symphony.",
        "Zhang W, Li X. A title. 2020.",
        "J. Doé. 2020. Accents are folded.",
    ]
    no = [
        "John Doe and A. Smith. 2020. T.",
        "Jane Doering. 2020. T.",
        "Wenhao Zhang, X. Li. 2020. T.",
        "Smith, A. Doe effects. 2020.",
    ]
    for t in yes:
        assert self_citations([_ref(t)], names).self_refs, t
    for t in no:
        assert not self_citations([_ref(t)], names).self_refs, t


def test_bib_author_field_is_used():
    doc = Document(
        path=Path("refs.bib"),
        kind="bib",
        tex_files={
            "refs.bib": "@article{a, title={Doe effects in widgets}, author={Smith, Anna and Doe, Jane}, year=2020}\n"
            "@article{b, title={Jane Doe's theorem}, author={Smith, Anna}, year=2021}"
        },
    )
    sc = self_citations(references_for(doc), names_from_identity(["Jane Doe"]))
    assert [r.label for r, _ in sc.self_refs] == ["a"] and sc.total == 2


def _selfcite_bib(k, n):
    entries = []
    for i in range(n):
        who = "Doe, Jane and Roe, Richard" if i < k else f"Other{i}, Person"
        entries.append(f"@article{{r{i}, title={{Paper {i} about things}}, author={{{who}}}, year=2020}}")
    return "\n".join(entries)


def test_cite009_levels(tmp_path):
    bib = tmp_path / "refs.bib"
    ctx = Context(identity=["Jane Doe", "Example University"])
    bib.write_text(_selfcite_bib(10, 20))  # 50%: well above the 95th percentile
    f = [x for x in check_document(bib, ctx) if x.rule_id == "CITE009"]
    assert len(f) == 1 and f[0].severity.value == "warning" and "10 of 20 references (50%)" in f[0].message
    assert f[0].snippet.startswith("r0; r1")
    bib.write_text(_selfcite_bib(2, 40))  # 5%: normal
    f = [x for x in check_document(bib, ctx) if x.rule_id == "CITE009"]
    assert f[0].severity.value == "info" and "median" in f[0].message
    bib.write_text(_selfcite_bib(3, 8))  # 38% but only 3 references: not worth a warning
    assert [x for x in check_document(bib, ctx) if x.rule_id == "CITE009"][0].severity.value == "info"
    # no names, no rule; offline, no network
    assert not [x for x in check_document(bib, Context(identity=["Example University"])) if x.rule_id == "CITE009"]


def test_related_short_names():
    w = R.Work("W1", "T", 2020, ["Brown, Tom B.", "Ann Lee"], None)
    assert w.short() == "“T” (Brown et al., 2020)"
    assert R.Work("W2", "T", None, [], None).short() == "“T”"


def test_unanswered_retraction_check_is_reported(tmp_path):
    bib = tmp_path / "refs.bib"
    bib.write_text(BIB)
    graph = FakeGraph()

    def web(req):
        return Response(0, "") if "filter=doi" in req.url and "crossref" in req.url else graph(req)

    ctx = Context(online=True, citations=Settings(sources=("crossref",), related=False), fetch=web)
    f = [x for x in check_document(bib, ctx) if x.rule_id == "CITE006"]
    assert len(f) == 1 and f[0].severity.value == "warning" and f[0].message.startswith("6 references could not")
