from blindlint.engine import check_document
from blindlint.registry import Context


def ids(findings):
    return sorted({f.rule_id for f in findings})


def by_rule(findings, rule_id):
    return [f for f in findings if f.rule_id == rule_id]


def test_clean_pdf_has_no_findings(pdf):
    p = pdf([["Anonymous Authors", "Abstract", "We study attention."], ["References", "[1] Smith et al. 2020."]])
    assert check_document(p, Context()) == []


def test_pdf_author_metadata(pdf):
    p = pdf([["Hello"]], author="Jane Doe")
    f = by_rule(check_document(p, Context()), "ANON001")
    assert f and "Jane Doe" in f[0].message and f[0].severity.value == "error"


def test_anonymous_author_metadata_is_fine(pdf):
    p = pdf([["Hello"]], author="Anonymous Author(s)")
    assert by_rule(check_document(p, Context()), "ANON001") == []


def test_acknowledgements_heading_and_grant(pdf):
    p = pdf([["Intro text."], ["Acknowledgments", "This work was partially supported by NSF grant No. IIS-2134567."]])
    f = by_rule(check_document(p, Context()), "ANON002")
    msgs = " ".join(x.message for x in f)
    assert "Acknowledgments" in msgs and "Funding" in msgs
    assert all(x.location.page == 2 for x in f)


def test_acknowledge_in_normal_prose_is_fine(pdf):
    p = pdf([["We acknowledge that our method has limitations on long inputs."]])
    assert by_rule(check_document(p, Context()), "ANON002") == []


def test_self_citation_across_line_break(pdf):
    p = pdf([["As shown in our previous", "work [12], attention helps.", "We previously proposed a sparse variant [3]."]])
    f = by_rule(check_document(p, Context()), "ANON004")
    assert len(f) == 2
    assert "our previous work [12]" in f[0].snippet


def test_third_person_citation_is_fine(pdf):
    p = pdf([["Smith et al. [12] showed that previous work on attention helps. Our method extends it."]])
    assert by_rule(check_document(p, Context()), "ANON004") == []


def test_email(pdf):
    p = pdf([["Jane Doe", "jane.doe@uni.edu", "{alice,bob}@lab.org", "anon@example.com"]])
    f = by_rule(check_document(p, Context()), "ANON005")
    found = {x.message for x in f}
    assert "Email address: jane.doe@uni.edu" in found
    assert any("{alice,bob}@lab.org" in m for m in found)
    assert not any("example.com" in m for m in found)


def test_links(pdf):
    p = pdf(
        [
            [
                "Our code is available at https://github.com/janedoe/fastattn.",
                "We compare with https://github.com/pytorch/pytorch as a baseline library.",
                "Data: https://www.dropbox.com/s/abc/data.zip",
                "More at https://janedoe.github.io/",
                "Anonymous code: https://anonymous.4open.science/r/fastattn-1234",
            ]
        ],
        links=[(1, "https://github.com/janedoe/hidden-link")],
    )
    f = by_rule(check_document(p, Context()), "ANON003")
    text = " ".join(x.message for x in f)
    assert "janedoe/fastattn" in text
    assert "dropbox" in text
    assert "janedoe.github.io" in text
    assert "hidden-link" in text  # link annotation that is not visible in the text
    assert "pytorch" not in text
    assert "anonymous.4open.science" not in text


def test_allow_urls(pdf):
    p = pdf([["Our code is available at https://github.com/janedoe/fastattn."]])
    assert by_rule(check_document(p, Context(allow_urls=["github.com/janedoe/"])), "ANON003") == []


def test_identity_terms_in_text_and_metadata(pdf):
    p = pdf([["Experiments ran on the Example", "University cluster."]], author="J. Doe")
    f = by_rule(check_document(p, Context(identity=["Example University", "J. Doe"])), "ANON007")
    wheres = {(x.location.page, x.location.where) for x in f}
    assert (1, None) in wheres and (None, "PDF metadata") in wheres


def test_self_citation_needs_a_citation_when_ambiguous(pdf):
    # Real sentences from accepted papers that talk about the paper itself, not earlier work.
    sentences = [
        "We extend our method to video foundation models, such as VideoMAE.",
        "In our initial analysis, we investigate the impact of the temperature.",
        "This anchoring process builds upon our analytical approach in Section 2.",
        "Motivated by that, we extend our theory and demonstrate identifiability.",
        "It is inspired by our preliminary results that suggest good performance.",
        "We further discuss the limitations of our work (Section A.1) as well.",
        "As we have already shown, the bound is tight.",
    ]
    p = pdf([sentences])
    assert by_rule(check_document(p, Context()), "ANON004") == []
    p2 = pdf([["As discussed in our recent paper (Lee et al., 2023), sparsity helps.", "This builds on our prior work."]])
    assert len(by_rule(check_document(p2, Context()), "ANON004")) == 2


def test_tex_project(tex):
    root = tex(
        {
            "main.tex": "\\documentclass{article}\n\\usepackage[final]{neurips_2026}\n"
            "% our previous work [3] (a comment, ignored)\n"
            "\\begin{document}\n\\input{sections/intro}\n"
            "\\section*{Acknowledgements}\nThanks.\n\\end{document}\n",
            "sections/intro.tex": "Intro.\nThis extends our earlier\nmethod \\cite{x}.\n",
        }
    )
    f = check_document(root, Context())
    assert {"ANON002", "ANON004", "ANON006"} <= set(ids(f))
    anon004 = by_rule(f, "ANON004")
    assert len(anon004) == 1
    assert anon004[0].location.file.endswith("intro.tex") and anon004[0].location.line == 2
    anon006 = by_rule(f, "ANON006")[0]
    assert anon006.location.line == 2


def test_tex_final_copy_macro(tex):
    root = tex({"main.tex": "\\documentclass{article}\n\\usepackage{iclr2027_conference}\n\\iclrfinalcopy\n"})
    assert ids(check_document(root, Context())) == ["ANON006"]
    root2 = tex({"main.tex": "\\documentclass{article}\n\\usepackage{iclr2027_conference}\n%\\iclrfinalcopy\n"})
    assert check_document(root2, Context()) == []


def anon008(path):
    return by_rule(check_document(path, Context()), "ANON008")


def test_author_block_detected_without_identity(pdf):
    p = pdf(
        [
            [
                "Published as a conference paper at ICLR 2027",
                "Sparse Attention at Scale",
                "Van An Nguyen1, Jane Roe2",
                "1Example State University 2Acme Research Lab",
                "Abstract",
                "We study attention.",
            ]
        ]
    )
    f = anon008(p)
    assert len(f) == 1 and f[0].location.page == 1
    assert "author names and affiliations" in f[0].message
    assert "Jane Roe" in f[0].snippet


def test_affiliation_only_detected(pdf):
    p = pdf([["A Study of Sparse Attention", "Department of Computer Science, Example State University", "Abstract"]])
    assert "affiliations" in anon008(p)[0].message


def test_anonymous_block_not_flagged(pdf):
    p = pdf(
        [
            [
                "Under review as a conference paper at ICLR 2027",
                "Sparse Attention at Scale",
                "Anonymous authors",
                "Paper under double-blind review",
                "Abstract",
            ]
        ]
    )
    assert anon008(p) == []


def test_two_line_title_not_flagged(pdf):
    p = pdf([["Scaling Sparse Attention for", "Large Language Models", "Abstract", "We study attention."]])
    assert anon008(p) == []
    p2 = pdf([["Neural Radiance", "Fields Revisited", "Abstract"]])
    assert anon008(p2) == []


def test_author_line_heuristic():
    from blindlint.rules.anonymity import _looks_like_author_line as names

    for line in [
        "Jane Doe1, John Smith2",
        "Nguyễn Văn An, Trần Thị Bình",
        "Yann LeCun",
        "Jean-Luc O’Neil and Geoffrey E. Hinton",
    ]:
        assert names(line), line
    for line in ["Large Language Models", "Attention Is All You Need", "BERT Rediscovers", "Paper under double-blind review"]:
        assert not names(line), line


def test_split_accents_are_joined():
    from blindlint.loaders import fix_accents

    assert (
        fix_accents("Bernhard Sch¨olkopf, Franc ¸ois Fleuret, Jos´e Garc´ıa")
        == "Bernhard Schölkopf, François Fleuret, José García"
    )
    assert fix_accents("x^2 and a~b") == "x^2 and a~b"


def test_icml_author_line_with_split_accents():
    from blindlint.loaders import fix_accents
    from blindlint.rules.anonymity import _looks_like_author_line

    assert _looks_like_author_line(fix_accents("Gonc ¸alo Mordido1 2 Pranshu Malviya 1 2 Aristide Baratin 3"))
