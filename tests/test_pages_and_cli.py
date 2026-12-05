import json

from conftest import FILLER

from blindlint.cli import main
from blindlint.engine import check_document
from blindlint.registry import Context
from blindlint.venues import VENUES, get_venue


def paper(main_pages: int, tail: list[list[str]] | None = None, partial_last=True):
    pages = [list(FILLER) for _ in range(main_pages)]
    if partial_last:
        pages.append(FILLER[:10] + ["References", "[1] A. Author. A paper. 2020."])
    else:
        pages.append(["References", "[1] A. Author. A paper. 2020."])
    return pages + (tail or [])


def page_findings(path, venue):
    return [f for f in check_document(path, Context(venue=get_venue(venue))) if f.rule_id.startswith("PAGE")]


def test_within_limit(pdf):
    p = pdf(paper(8))  # 8 full pages + references on page 9 with some main text before them = 9 pages
    f = page_findings(p, "iclr2027")
    assert len(f) == 1 and f[0].severity.value == "info" and "9 of 9" in f[0].message


def test_over_limit(pdf):
    p = pdf(paper(9))
    f = page_findings(p, "iclr2027")
    assert f[0].severity.value == "error" and "page 10" in f[0].message


def test_references_at_top_of_page_do_not_count_that_page(pdf):
    p = pdf(paper(9, partial_last=False))
    f = page_findings(p, "iclr2027")
    assert f[0].severity.value == "info" and "9 of 9" in f[0].message


def test_exempt_section_ends_main_text(pdf):
    pages = [list(FILLER) for _ in range(8)] + [["Limitations", "Our method is slow."], ["References", "[1] X."]]
    f = page_findings(pdf(pages), "acl-long")
    assert [x.severity.value for x in f] == ["info"]


def test_required_limitations_missing(pdf):
    f = page_findings(pdf(paper(3)), "acl-long")
    assert any(x.rule_id == "PAGE002" and x.severity.value == "error" for x in f)


def test_numbered_heading(pdf):
    pages = [list(FILLER) for _ in range(4)] + [["7 Limitations", "Slow."], ["References"]]
    f = page_findings(pdf(pages), "acl-short")
    assert [x.severity.value for x in f] == ["info"]


def test_no_references_heading(pdf):
    f = page_findings(pdf([list(FILLER)] * 10), "icml2027")
    assert f[0].severity.value == "error" and "Could not find" in f[0].message


def test_all_venues_have_sources():
    for v in VENUES.values():
        assert v.source.startswith("https://") and (v.max_pages is None or v.max_pages > 0)
        assert v.verified or "nverified" in v.notes, f"{v.key}: say in the notes why it is unverified"


def test_cli_exit_codes_and_json(pdf, capsys):
    clean = pdf([["Hello."], ["References"]])
    dirty = pdf([["Hello."]], author="Jane Doe")
    assert main(["check", str(clean)]) == 0
    capsys.readouterr()
    assert main(["check", str(dirty), "--format", "json"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["files"][str(dirty)][0]["rule"] == "ANON001"
    assert main(["check", str(dirty), "--fail-on", "never"]) == 0
    assert main(["check", str(dirty), "--ignore", "ANON001"]) == 0


def test_cli_github_format(pdf, capsys):
    dirty = pdf([["Contact jane@uni.edu"]])
    main(["check", str(dirty), "--format", "github"])
    out = capsys.readouterr().out
    assert out.startswith("::error file=") and "title=ANON005" in out


def test_cli_config_file(pdf, tmp_path, monkeypatch, capsys):
    p = pdf([["Work done at Example Lab."], ["References"]])
    (tmp_path / "blindlint.toml").write_text('identity = ["Example Lab"]\nvenue = "iclr2027"\n')
    monkeypatch.chdir(tmp_path)
    assert main(["check", str(p), "--show-info"]) == 1
    out = capsys.readouterr().out
    assert "ANON007" in out and "PAGE001" in out


def test_cli_unknown_venue(pdf, capsys):
    assert main(["check", str(pdf([["x"]])), "--venue", "nope"]) == 2


def test_cli_missing_file(capsys):
    assert main(["check", "does-not-exist.pdf"]) == 2


def test_venue_lookup_by_plain_name_alias_and_year():
    assert get_venue("ICLR").key == "iclr"
    assert get_venue("iclr2027").key == "iclr"
    assert get_venue("ICLR 2027").key == "iclr"
    assert get_venue("neurips2026").key == "neurips"
    assert get_venue("arr").key == "acl" and get_venue("acl-long").key == "acl"
    assert get_venue("emnlp-short").key == "acl-short"
    assert get_venue("iclr").label == "ICLR (9 pages, 2027 rules)"


def test_neurips_review_line_number_glued_to_heading(pdf):
    # NeurIPS review mode prints line numbers right after the text: "References325".
    pages = [list(FILLER) for _ in range(9)] + [FILLER[:10] + ["References325", "[1] A. Author. A paper. 2020."]]
    f = page_findings(pdf(pages), "neurips")
    assert "page 10" in f[0].message and "References" in f[0].message


def test_small_caps_heading_split_by_extraction(pdf):
    # ICLR's small-caps headings can come out as "A CKNOWLEDGMENTS".
    pages = [list(FILLER) for _ in range(8)] + [FILLER[:10] + ["7 A CKNOWLEDGMENTS", "We thank."], ["REFERENCES"]]
    f = page_findings(pdf(pages), "iclr")
    assert f[0].severity.value == "info" and "9 of 9" in f[0].message


def test_references_label_inside_a_figure_is_ignored(pdf):
    figure = ["(a) (b) (c)", "References", "Baseline Ours(RATD)"]
    pages = [list(FILLER), figure + FILLER[:30]] + [list(FILLER) for _ in range(7)]
    pages.append(FILLER[:10] + ["References"] + [f"[{i}] A. Author. A paper. In Proc. {2000 + i}." for i in range(12)])
    f = page_findings(pdf(pages), "iclr")
    assert f[0].severity.value == "error" and "page 10" in f[0].message
