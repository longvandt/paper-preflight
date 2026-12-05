from dataclasses import replace

from blindlint.engine import check_document
from blindlint.registry import Context
from blindlint.rules.words import count_words, detex
from blindlint.venues import get_venue, parse_venue

WORDY = parse_venue(
    "wordy",
    {
        "name": "Wordy",
        "full_name": "Journal of Word Limits",
        "kind": "journal",
        "fields": ["science"],
        "review": "single-blind",
        "max_words": 100,
        "max_abstract_words": 20,
        "exempt_headings": ["Methods"],
        "source": "https://example.org/guide",
    },
)

TEN = "one two three four five six seven eight nine ten"


def word_findings(path, venue=WORDY):
    return {f.rule_id: f for f in check_document(path, Context(venue=venue)) if f.rule_id.startswith("WORD")}


def test_count_words_ignores_line_numbers_and_joins_hyphenation():
    assert count_words("12 The quick brown\n13 fox jum-\nped over.") == 6
    assert count_words("Results325\nare state-of-the-art, 93.4% on GLUE.") == 6


def test_detex_drops_math_figures_and_citations():
    src = r"We \emph{show} that $x^2$ grows~\cite{a}. \begin{figure}caption words here\end{figure} Done."
    assert count_words(detex(src)) == 5


def test_pdf_within_limits(pdf):
    p = pdf([["Title of the paper", "Abstract", TEN, "1 Introduction", TEN, TEN, "References", "[1] A. B. 2020."]])
    f = word_findings(p)
    assert f["WORD001"].severity.value == "info" and "of 100 allowed words" in f["WORD001"].message
    assert f["WORD002"].severity.value == "info" and "10 of 20" in f["WORD002"].message


def test_pdf_over_limits_and_methods_do_not_count(pdf):
    body = [TEN] * 13  # 130 words of main text plus the heading
    p = pdf([["Abstract", TEN, TEN, TEN, "Introduction", *body, "Methods", *[TEN] * 30, "References", "[1] A. 2020."]])
    f = word_findings(p)
    assert f["WORD001"].severity.value == "error" and "Methods" in f["WORD001"].message
    assert f["WORD002"].severity.value == "error" and "30 words" in f["WORD002"].message


def test_abstract_ends_at_any_first_numbered_section(pdf):
    p = pdf([["Abstract", TEN, "1 Problem Setting", TEN, "References", "[1] 2020."]])
    assert "10 of 20" in word_findings(p)["WORD002"].message


def test_pdf_slightly_over_is_a_warning(pdf):
    p = pdf([["Abstract", TEN, "Introduction", *[TEN] * 10, "five more words right here", "References", "[1] 2020."]])
    assert word_findings(p)["WORD001"].severity.value == "warning"


def test_tex_counts_and_missing_abstract(tex):
    root = tex(
        {
            "main.tex": "\\documentclass{article}\\begin{document}\\begin{abstract}"
            + TEN
            + "\\end{abstract}\\section{Introduction}\\input{intro}\\bibliography{refs}\\end{document}",
            "intro.tex": (TEN + " $a+b$ ") * 12,
        }
    )
    f = word_findings(root)
    assert f["WORD001"].severity.value == "error" and "has 121 words" in f["WORD001"].message
    assert "10 of 20" in f["WORD002"].message

    root2 = tex({"main.tex": "\\begin{document}\\maketitle " + TEN + "\\end{document}"})
    f2 = word_findings(root2)
    assert f2["WORD002"].severity.value == "warning" and "Could not find the abstract" in f2["WORD002"].message


def test_no_word_rules_without_word_limits(pdf):
    p = pdf([["Abstract", TEN, "Introduction", TEN, "References"]])
    assert word_findings(p, get_venue("iclr")) == {}
    assert word_findings(p, replace(WORDY, max_abstract_words=None)).keys() == {"WORD001"}


def test_word_limits_in_label():
    assert WORDY.label == "Wordy (100 words)"
    assert replace(WORDY, max_pages=8).label == "Wordy (8 pages, 100 words)"


def test_abstract_stops_before_first_page_footnotes(pdf):
    p = pdf(
        [
            ["Title", "Abstract", TEN, "*Equal contribution.", "31st Conference on Something, City."],
            ["1 Introduction", TEN, "References", "[1] 2020."],
        ]
    )
    f = word_findings(p)
    assert "10 of 20" in f["WORD002"].message
    assert 'counted up to "References"' in f["WORD001"].message
