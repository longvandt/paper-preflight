"""Ghost-citation checks. All HTTP is faked: no test touches the network."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from blindlint import api
from blindlint.citations.bibtex import latex_to_text, parse_bibtex, split_authors
from blindlint.citations.http import HttpClient, user_agent
from blindlint.citations.match import Record, compare
from blindlint.citations.refs import Reference, find_arxiv, find_doi, guess_title, references_for, should_check
from blindlint.citations.sources import Request, Response, Settings
from blindlint.citations.verify import AUTHORS, BAD_ID, NOT_FOUND, UNCHECKED, VERIFIED, WRONG_ID, YEAR, lookup, run_lookup
from blindlint.cli import main
from blindlint.engine import check_document
from blindlint.loaders import load
from blindlint.model import Location
from blindlint.registry import Context

# --------------------------------------------------------------------------- fake databases


def crossref_item(title, authors, year, doi):
    return {
        "DOI": doi,
        "title": [title],
        "author": [{"given": a.split()[0], "family": a.split()[-1]} for a in authors],
        "issued": {"date-parts": [[year]]},
    }


VASWANI = ("Attention Is All You Need", ["Ashish Vaswani", "Noam Shazeer", "Niki Parmar"], 2017, "10.5555/attn")
HE = (
    "Deep Residual Learning for Image Recognition",
    ["Kaiming He", "Xiangyu Zhang", "Shaoqing Ren", "Jian Sun"],
    2016,
    "10.1109/cvpr.2016.90",
)
UNRELATED = ("Using Mixture of Experts to Accelerate Dataset Distillation", ["Zhi Xu"], 2024, "10.1/xyz")

ARXIV_EMPTY = '<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><title>q</title></feed>'
ARXIV_ADAM = (
    '<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><entry><id>http://arxiv.org/abs/1412.6980v9</id>'
    "<title>Adam: A Method for Stochastic\n  Optimization</title><published>2014-12-22T13:54:29Z</published>"
    "<author><name>Diederik P. Kingma</name></author><author><name>Jimmy Ba</name></author></entry></feed>"
)


class FakeWeb:
    """Answers requests like the real databases would for a handful of known papers."""

    def __init__(self, down=()):
        self.down = set(down)
        self.urls: list[str] = []

    def __call__(self, req: Request) -> Response:
        self.urls.append(req.url)
        url = req.url
        if any(d in url for d in self.down):
            return Response(0, "", "connection refused")
        if "api.crossref.org/works/" in url:
            if "10.1109/cvpr.2016.90" in url:
                return Response(200, json.dumps({"message": crossref_item(*HE)}))
            return Response(404, "Resource not found.")
        if "api.crossref.org/works?" in url:
            items = []
            if "attention" in url.lower():
                items.append(crossref_item(*VASWANI))
            if "residual" in url.lower():
                items.append(crossref_item(*HE))
            if "folding" in url.lower():
                items.append(crossref_item(*UNRELATED))
            return Response(200, json.dumps({"message": {"items": items}}))
        if "doi.org/api/handles/" in url:
            return Response(404, '{"responseCode":100}') if "9999" in url else Response(200, '{"responseCode":1}')
        if "export.arxiv.org" in url:
            if "1412.6980" in url or "ti%3AAdam" in url:
                return Response(200, ARXIV_ADAM)
            return Response(200, ARXIV_EMPTY)
        if "dblp.org" in url:
            return Response(200, json.dumps({"result": {"hits": {}}}))
        if "semanticscholar" in url:
            return Response(404, '{"error":"Title match not found"}')
        if "openalex" in url:
            return Response(200, json.dumps({"results": []}))
        return Response(404, "")


BIB = r"""
@string{nips = "Advances in Neural Information Processing Systems"}
@inproceedings{vaswani2017,
  title = {Attention Is All You Need},
  author = {Vaswani, Ashish and Shazeer, Noam and Parmar, Niki},
  booktitle = nips,
  year = {2017}
}
@article{kingma2014,
  title = {{Adam}: A Method for Stochastic Optimization},
  author = {Diederik P. Kingma and Jimmy Ba},
  journal = {arXiv preprint arXiv:1412.6980},
  year = 2014
}
@inproceedings{fake2024,
  title = {Recursive Gradient Folding for Sparse Mixture-of-Experts Distillation},
  author = {Kowalczyk, Anna and Brightwater, Samuel},
  booktitle = {Proceedings of ICML},
  year = {2024}
}
@article{wrongauthors,
  title = {Deep Residual Learning for Image Recognition},
  author = {Smith, John and Doe, Jane},
  year = {2016}
}
@article{baddoi,
  title = {Some Paper},
  author = {Nobody, A.},
  year = {2020},
  doi = {10.9999/not.real}
}
@misc{pytorch, title = {PyTorch}, howpublished = {\url{https://pytorch.org}}}
"""


def bib_refs(text=BIB):
    return {r.label: r for r in references_for(_bib_doc(text))}


def _bib_doc(text):
    from blindlint.model import Document

    return Document(path=Path("refs.bib"), kind="bib", tex_files={"refs.bib": text})


def run(ref, web=None, **settings):
    return run_lookup(lookup(ref, Settings(**settings)), web or FakeWeb())


# --------------------------------------------------------------------------- BibTeX


def test_bibtex_parser_handles_strings_nesting_and_latex():
    entries = {e.key: e for e in parse_bibtex(BIB)}
    assert entries["vaswani2017"].get("booktitle") == "Advances in Neural Information Processing Systems"
    assert entries["kingma2014"].get("title") == "Adam: A Method for Stochastic Optimization"
    assert entries["kingma2014"].get("year") == "2014"
    assert entries["vaswani2017"].line == 3
    assert "pytorch" in entries


def test_latex_to_text_and_authors():
    assert latex_to_text(r"Schr{\"o}dinger \emph{and} G\'{e}rard --- {GPU}s") == "Schrödinger and Gérard — GPUs"
    assert split_authors("Vaswani, Ashish and Noam Shazeer and Ludwig van Beethoven and others") == [
        "Vaswani",
        "Shazeer",
        "van Beethoven",
    ]


def test_bib_references_have_ids_and_types():
    refs = bib_refs()
    assert refs["kingma2014"].arxiv == "1412.6980"
    assert refs["baddoi"].doi == "10.9999/not.real"
    assert refs["vaswani2017"].authors == ["Vaswani", "Shazeer", "Parmar"]
    assert not should_check(refs["pytorch"])  # web pages are not looked up
    assert should_check(refs["fake2024"])


def test_identifier_and_title_helpers():
    assert find_doi("see https://doi.org/10.1145/3292500.3330701.") == "10.1145/3292500.3330701"
    assert find_arxiv("arXiv preprint arXiv:2106.09685v2, 2021") == "2106.09685"
    assert find_arxiv("CoRR, abs/1810.04805") == "1810.04805"
    assert (
        guess_title("Ashish Vaswani, Noam Shazeer. 2017. Attention is all you need. In NeurIPS.") == "Attention is all you need"
    )
    assert guess_title("A. Vaswani and N. Shazeer. Attention is all you need. In NeurIPS, 2017.") == "Attention is all you need"
    assert (
        guess_title('K. He and J. Sun, "Deep residual learning for image recognition," in CVPR, 2016.')
        == "Deep residual learning for image recognition"
    )


# --------------------------------------------------------------------------- matching


def test_matching_title_authors_year():
    ref = Reference(
        "Vaswani et al. 2017. Attention is all you need.", Location("x"), "1", title="Attention is all you need", year=2017
    )
    good = compare(ref, Record("Crossref", "Attention Is All You Need", ["Ashish Vaswani"], 2017))
    assert good.good
    wrong = compare(ref, Record("Crossref", "Attention Is All You Need", ["Someone Else"], 2017))
    assert wrong.title_ok and wrong.authors_ok is False
    late = compare(ref, Record("Crossref", "Attention Is All You Need", ["Ashish Vaswani"], 2025))
    assert late.year_ok is False and not late.good
    other = compare(ref, Record("Crossref", "Attention mechanisms in computer vision: a survey", ["Vaswani"], 2017))
    assert not other.title_ok


def test_title_found_inside_raw_text_without_extracted_title():
    ref = Reference("[4] A. Vaswani et al., Attention is all you need, NeurIPS 2017", Location("x"), "[4]", year=2017)
    assert compare(ref, Record("DBLP", "Attention is All you Need", ["Ashish Vaswani"], 2017)).good


# --------------------------------------------------------------------------- lookups


def test_verified_by_title_search():
    r = run(bib_refs()["vaswani2017"])
    assert r.status == VERIFIED and r.match.record.source == "Crossref"


def test_arxiv_id_verified():
    assert run(bib_refs()["kingma2014"]).status == VERIFIED


def test_invented_reference_not_found():
    r = run(bib_refs()["fake2024"])
    assert r.status == NOT_FOUND
    assert "Crossref" in r.reached and not r.failed


def test_real_title_wrong_authors():
    r = run(bib_refs()["wrongauthors"])
    assert r.status == AUTHORS and r.match.record.authors[0] == "Kaiming He"


def test_doi_that_does_not_exist():
    assert run(bib_refs()["baddoi"]).status == BAD_ID


def test_doi_of_a_different_paper():
    ref = bib_refs()["vaswani2017"]
    ref.doi = "10.1109/cvpr.2016.90"
    r = run(ref)
    assert r.status == WRONG_ID and "Residual" in r.match.record.title


def test_arxiv_id_that_does_not_exist():
    ref = Reference("x", Location("x"), "k", title="Something new", arxiv="2401.99999", kind="article")
    web = FakeWeb()
    # arXiv says no such entry, and doi.org agrees once the DOI is unknown there too
    web_404 = lambda req: Response(404, "") if "doi.org" in req.url else web(req)  # noqa: E731
    assert run(ref, web_404).status == BAD_ID


def test_year_mismatch_is_reported_separately():
    ref = bib_refs()["vaswani2017"]
    ref.year = 2012
    assert run(ref).status == YEAR


def test_everything_down_is_unchecked_not_missing():
    web = FakeWeb(down=("crossref", "dblp", "semanticscholar", "openalex", "arxiv", "doi.org"))
    assert run(bib_refs()["fake2024"], web).status == UNCHECKED


def test_browser_mode_skips_arxiv():
    web = FakeWeb()
    run(bib_refs()["fake2024"], web, browser=True)
    assert not any("arxiv.org" in u for u in web.urls)


def test_contact_email_only_when_given():
    web = FakeWeb()
    run(bib_refs()["vaswani2017"], web)
    assert not any("mailto" in u for u in web.urls)
    web = FakeWeb()
    run(bib_refs()["vaswani2017"], web, contact="me@example.org")
    assert any("mailto=me%40example.org" in u for u in web.urls)
    assert "mailto" not in user_agent() and "github.com/longvandt/blindlint" in user_agent()


# --------------------------------------------------------------------------- HTTP client


class FakeRaw:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, url, headers, timeout):
        self.calls.append((url, headers))
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a


class FakeClock:
    def __init__(self):
        self.t = 0.0
        self.slept = []

    def now(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


def test_http_cache_rate_limit_and_retry(tmp_path):
    raw = FakeRaw([(429, {"Retry-After": "5"}, ""), (200, {}, '{"ok": 1}'), (200, {}, '{"ok": 2}')])
    clock = FakeClock()
    http = HttpClient(cache_dir=tmp_path, fetch=raw, sleep=clock.sleep, clock=clock.now)
    a = http.get(Request("Crossref", "https://api.crossref.org/works?q=a", 1.0))
    assert a.status == 200 and a.body == '{"ok": 1}'
    assert 5.0 in clock.slept  # honoured Retry-After
    assert raw.calls[0][1]["User-Agent"].startswith("blindlint/")
    # same URL again: served from the cache, no request
    again = http.get(Request("Crossref", "https://api.crossref.org/works?q=a", 1.0))
    assert again.body == '{"ok": 1}' and len(raw.calls) == 2 and http.cache_hits == 1
    # a new URL to the same source waits for the interval
    clock.slept.clear()
    http.get(Request("Crossref", "https://api.crossref.org/works?q=b", 1.0))
    assert clock.slept and clock.slept[0] == pytest.approx(1.0)


def test_http_network_error_and_bot_wall(tmp_path):
    http = HttpClient(
        cache_dir=tmp_path,
        fetch=FakeRaw([OSError("down"), (200, {}, "<!doctype html><title>bot?</title>")]),
        sleep=lambda s: None,
    )
    assert http.get(Request("DBLP", "https://dblp.org/a", 0)).status == 0
    assert http.get(Request("DBLP", "https://dblp.org/b", 0)).status == 0
    assert not list(tmp_path.iterdir())  # failures are not cached


# --------------------------------------------------------------------------- rules end to end


def test_offline_by_default_makes_no_requests(tmp_path):
    bib = tmp_path / "refs.bib"
    bib.write_text(BIB)

    def explode(req):
        raise AssertionError("network used without --online")

    findings = check_document(bib, Context(fetch=explode))
    assert not [f for f in findings if f.rule_id.startswith("CITE")]


def test_rules_on_a_bib_file(tmp_path):
    bib = tmp_path / "refs.bib"
    bib.write_text(BIB)
    findings = check_document(bib, Context(online=True, citations=Settings(), fetch=FakeWeb()))
    by = {}
    for f in findings:
        by.setdefault(f.rule_id, []).append(f)
    assert [f.location.where for f in by["CITE001"]] == ["@article{baddoi}"]
    assert [f.location.where for f in by["CITE002"]] == ["@inproceedings{fake2024}"]
    assert [f.location.where for f in by["CITE003"]] == ["@article{wrongauthors}"]
    assert by["CITE001"][0].location.line > 1
    assert "2 verified" in by["CITE005"][0].message and "1 skipped" in by["CITE005"][0].message


def test_ignore_refs_and_rule_ignore(tmp_path):
    bib = tmp_path / "refs.bib"
    bib.write_text(BIB)
    ctx = Context(online=True, citations=Settings(), fetch=FakeWeb(), ignore_refs=["fake2024", "Some Paper"])
    ids = [f.rule_id for f in check_document(bib, ctx)]
    assert "CITE002" not in ids and "CITE001" not in ids
    ctx = Context(online=True, citations=Settings(), fetch=FakeWeb())
    ids = [f.rule_id for f in check_document(bib, ctx, ignore={"CITE003"})]
    assert "CITE003" not in ids and "CITE002" in ids


def test_latex_project_checks_only_cited_entries(tex):
    root = tex(
        {
            "main.tex": "\\documentclass{article}\\begin{document}\nAs shown by \\citet{vaswani2017} and \\cite[p.~3]{fake2024,kingma2014}.\n"
            "\\bibliography{refs}\n\\end{document}\n",
            "refs.bib": BIB,
        }
    )
    refs = references_for(load(root))
    assert sorted(r.label for r in refs) == ["fake2024", "kingma2014", "vaswani2017"]
    assert refs[0].location.file == "refs.bib"
    findings = check_document(root, Context(online=True, citations=Settings(), fetch=FakeWeb()))
    assert [f.location.where for f in findings if f.rule_id == "CITE002"] == ["@inproceedings{fake2024}"]


def test_thebibliography_items(tex):
    root = tex(
        {
            "main.tex": "\\documentclass{article}\\begin{document}\\cite{a}\n\\begin{thebibliography}{9}\n"
            "\\bibitem{a} K.~He, X.~Zhang, S.~Ren, and J.~Sun.\n\\newblock Deep residual learning for image recognition.\n\\newblock In CVPR, 2016.\n"
            "\\end{thebibliography}\\end{document}\n"
        }
    )
    refs = references_for(load(root))
    assert len(refs) == 1 and refs[0].title == "Deep residual learning for image recognition" and refs[0].location.line == 3


# --------------------------------------------------------------------------- PDFs


ACL_REFS = [
    "References",
    "Ashish Vaswani, Noam Shazeer, Niki Parmar, Jakob Uszkoreit, Llion Jones, Aidan N.",
    "Gomez, Lukasz Kaiser, and Illia Polosukhin. 2017. Attention is all you need. In",
    "Advances in Neural Information Processing Systems, pages 5998-6008.",
    "Anna Kowalczyk and Samuel Brightwater. 2024. Recursive gradient folding for sparse",
    "mixture-of-experts distillation. In Proceedings of ICML.",
    "Kaiming He, Xiangyu Zhang, Shaoqing Ren, and Jian Sun. 2016. Deep residual learning",
    "for image recognition. In CVPR.",
    "A Additional experiments",
    "This appendix is not a reference.",
]

IEEE_REFS = [
    "REFERENCES",
    "[1] J. Smith and J. Doe, \u201cDeep residual learning for image recognition,\u201d in Proc. CVPR,",
    "2016, pp. 770-778.",
    "[2] D. P. Kingma and J. Ba, \u201cAdam: A method for stochastic optimization,\u201d arXiv",
    "preprint arXiv:1412.6980, 2014.",
    "[3] J. Smith, \u201cA study of things,\u201d Journal of Stuff, 2020, doi: 10.9999/fake.5678.",
]


def test_pdf_author_year_references(pdf):
    path = pdf([["Introduction", "Body text."], ACL_REFS])
    refs = references_for(load(path))
    assert [r.title for r in refs] == [
        "Attention is all you need",
        "Recursive gradient folding for sparse mixture-of-experts distillation",
        "Deep residual learning for image recognition",
    ]
    assert all(r.location.page == 2 for r in refs) and refs[0].year == 2017
    findings = check_document(path, Context(online=True, citations=Settings(), fetch=FakeWeb()))
    notfound = [f for f in findings if f.rule_id == "CITE002"]
    assert len(notfound) == 1 and "Kowalczyk" in notfound[0].snippet


def test_pdf_numbered_references(pdf):
    path = pdf([["Introduction"], IEEE_REFS])
    refs = references_for(load(path))
    assert [r.label for r in refs] == ["[1]", "[2]", "[3]"]
    assert refs[1].arxiv == "1412.6980" and refs[2].doi == "10.9999/fake.5678"
    findings = check_document(path, Context(online=True, citations=Settings(), fetch=FakeWeb()))
    ids = sorted((f.rule_id, f.location.where) for f in findings if f.rule_id != "CITE005")
    assert ids == [("CITE001", "reference [3]"), ("CITE003", "reference [1]")]


def test_pdf_without_references_section(pdf):
    assert references_for(load(pdf([["Just a page."]]))) == []


# --------------------------------------------------------------------------- CLI, config and web


def test_cli_online_flag_and_bib_input(tmp_path, monkeypatch, capsys):
    bib = tmp_path / "refs.bib"
    bib.write_text(BIB)
    monkeypatch.chdir(tmp_path)
    import blindlint.rules.citations as rc

    seen = {}

    class Client:
        def __init__(self, contact=None, cache_dir=None):
            seen["contact"], seen["cache_dir"] = contact, cache_dir
            self.get = FakeWeb()

    monkeypatch.setattr("blindlint.citations.http.HttpClient", Client)
    assert rc  # module loaded
    code = main(["check", str(bib), "--online", "--no-cache", "--format", "json"])
    out = json.loads(capsys.readouterr().out)
    rules = {f["rule"] for f in out["files"][str(bib)]}
    assert code == 1 and {"CITE001", "CITE002", "CITE003"} <= rules
    assert seen["cache_dir"] is None and seen["contact"] is None
    # without --online: no lookups, and a tip says how to turn them on
    assert main(["check", str(bib)]) == 0
    assert "--online" in capsys.readouterr().out


def test_config_online_keys(tmp_path):
    from blindlint.config import ConfigError, load_config

    p = tmp_path / "blindlint.toml"
    p.write_text('online = true\ncontact = "me@example.org"\nignore_refs = ["x"]\ncitation_sources = ["crossref"]\n')
    cfg = load_config(p)
    assert cfg.online and cfg.contact == "me@example.org" and cfg.ignore_refs == ["x"] and cfg.citation_sources == ["crossref"]
    p.write_text('citation_sources = ["google"]\n')
    with pytest.raises(ConfigError):
        load_config(p)


def test_browser_session_round_trip(tmp_path):
    path = tmp_path / "upload"
    path.write_text(BIB)
    sess = api.citation_session(str(path), "refs.bib")
    web = FakeWeb()
    steps = 0
    while True:
        step = json.loads(sess.next())
        if step.get("done"):
            break
        steps += 1
        assert "export.arxiv.org" not in step["url"]  # no CORS there
        resp = web(Request(step["source"], step["url"], step["interval"]))
        sess.feed(resp.status, resp.body)
    rules = sorted(f["rule"] for f in step["findings"])
    assert steps > 0 and "CITE002" in rules and "CITE003" in rules and "CITE005" in rules
    assert all("location" in f for f in step["findings"])


def test_web_page_has_the_online_option():
    from blindlint.ui import render_page

    assert 'id="online"' in render_page("server") and "never uploaded" in render_page("pyodide", "x/")


def test_browser_findings_update_the_score_and_coverage(tmp_path):
    data = api.run_check(BIB.encode(), "refs.bib", {})
    cites = next(c for c in data["coverage"] if c["module"] == "citations")
    assert "citations" in data["skipped"] and "--online" in cites["note"]
    path = tmp_path / "upload"
    path.write_text(BIB)
    sess = api.citation_session(str(path), "refs.bib")
    web = FakeWeb()
    while True:
        step = json.loads(sess.next())
        if step.get("done"):
            break
        resp = web(Request(step["source"], step["url"], step["interval"]))
        sess.feed(resp.status, resp.body)
    merged = json.loads(api.add_citation_findings_json(json.dumps(data), json.dumps(step["findings"])))
    assert merged["readiness"]["score"] < data["readiness"]["score"] and merged["readiness"]["errors"] == 1
    assert next(c for c in merged["coverage"] if c["module"] == "citations")["status"] == "checked"
    assert "CITE001" in merged["report_markdown"]
