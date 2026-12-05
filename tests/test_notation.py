"""Notation checks (NOT001-NOT008) and the notation table."""

from __future__ import annotations

import json

from paper_preflight.cli import main
from paper_preflight.engine import check_document
from paper_preflight.loaders import load
from paper_preflight.notation.analyze import build_index
from paper_preflight.notation.meaning import clearly_different, noun_phrase
from paper_preflight.notation.symbols import parse_math
from paper_preflight.notation.table import notation_rows, render_table
from paper_preflight.notation.tex import collect_macros, expand, math_spans
from paper_preflight.registry import Context

PRE = "\\documentclass{article}\n\\usepackage{amsmath,bm}\n"


def run(tex, files: dict[str, str], rule: str | None = None):
    findings = check_document(tex(files), Context())
    return [f for f in findings if f.rule_id.startswith("NOT") and (rule is None or f.rule_id == rule)]


def doc(body: str, preamble: str = "") -> dict[str, str]:
    return {"main.tex": PRE + preamble + "\\begin{document}\n" + body + "\n\\end{document}\n"}


# ----------------------------------------------------------------------------- parsing


def test_symbols_keys_scripts_and_binding():
    info = parse_math(r"\mathcal{L}_{\text{CE}} = -\sum_{i=1}^{N} y_i \log \hat{y}_i")
    assert [a.key for a in info.uses()] == ["\\mathcal{L}_{\\text{CE}}", "y", "\\hat{y}"]
    assert info.first_rel == "="
    info = parse_math(r"\max_{\theta \in \Theta} \mathbb{E}_{x \sim p}[\ell(x;\theta)]")
    assert {"\\theta", "x"} <= info.bound
    assert "x" not in [a.key for a in info.uses()]
    assert parse_math(r"\int f(x)\,dx").bound == {"x"}


def test_words_transpose_and_styles():
    info = parse_math(r"\mathrm{softmax}(W^\top x) + \text{softmax} + p_\textrm{data} + x^{\rm odd}")
    assert ("softmax", "\\mathrm") in info.words and ("softmax", "\\text") in info.words
    assert ("data", "italic") not in info.words and ("odd", "italic") not in info.words
    assert info.transposes == ["^{\\top}"]
    assert [a.key for a in parse_math(r"{\bf x}' + \boldsymbol{\theta}").atoms] == ["\\mathbf{x}'", "\\bm{\\theta}"]


def test_sum_and_differences_are_operators():
    assert [a.key for a in parse_math(r"\Pi_{i=1}^n a_i").uses()] == ["a"]
    assert [a.key for a in parse_math(r"\Delta W + b").uses()] == ["W", "b"]


def test_macro_expansion_with_arguments_and_defaults():
    macros, conflicts = collect_macros(
        r"\newcommand{\vx}{\bm{x}} \newcommand\norm[1]{\lVert #1\rVert} \newcommand{\pr}[2][p]{#1(#2)} \def\R{\mathbb{R}}"
        r"\DeclareMathOperator*{\argmax}{arg\,max}"
    )
    assert expand(r"\norm{\vx} \in \R", macros) == r"{\lVert {\bm{x}}\rVert} \in {\mathbb{R}}"
    assert expand(r"\pr{y}", macros) == "{p(y)}"
    assert macros["argmax"].operator
    assert not conflicts


def test_math_spans():
    text = r"a $x$ b \(y\) c \[z\] d $$w$$ \begin{align*} u &= v \end{align*} e \$5 and $q$"
    spans = math_spans(text)
    assert [s.body.strip() for s in spans] == ["x", "y", "z", "w", "u &= v", "q"]
    assert [s.display for s in spans] == [False, False, True, True, True, False]


def test_meaning_helpers():
    assert noun_phrase("the learning rate, which is set to 0.1") == "learning rate"
    assert noun_phrase("the number of layers in the network") == "number of layers"
    assert clearly_different("dimension of the embedding", "Euclidean distance")
    assert not clearly_different("ratio of kept tokens", "proportion of remaining tokens")
    assert not clearly_different("multi-layer perceptron", "MLP")


# ----------------------------------------------------------------------------- rules


def test_used_before_defined(tex):
    filler = "Some text about the method. " * 40
    body = f"We optimize $\\theta$ with a simple rule.\n\n{filler}\n\nLet $\\theta$ denote the model parameters."
    f = run(tex, doc(body), "NOT001")
    assert len(f) == 1 and "\\theta" in f[0].message and "model parameters" in f[0].message
    assert f[0].location.line == 4


def test_where_clause_after_equation_is_on_time(tex):
    body = "\\begin{equation} L = \\sum_i \\ell(f(x_i), y_i) \\end{equation}\nwhere $\\ell$ is the loss and $y_i$ is the label."
    assert run(tex, doc(body), "NOT001") == []


def test_never_defined_is_one_note(tex):
    body = "We report $\\gamma$ and $\\kappa$ and again $\\gamma$. Let $x$ be the input. $\\mathbb{R}$ and $O(x)$."
    f = run(tex, doc(body), "NOT002")
    assert len(f) == 1 and f[0].severity.value == "info"
    assert "$\\gamma$ (2×" in f[0].message and "$\\kappa$" in f[0].message
    assert "$x$" not in f[0].message and "mathbb" not in f[0].message


def test_one_symbol_two_meanings(tex):
    body = "Let $d$ denote the embedding dimension.\n\nLater, let $d$ denote the Euclidean distance between points."
    f = run(tex, doc(body), "NOT003")
    assert len(f) == 1 and "embedding dimension" in f[0].message and "Euclidean distance" in f[0].message
    # same meaning in other words: fine
    body = "Let $\\eta$ denote the learning rate.\n\nHere $\\eta$ denotes the step size learning rate."
    assert run(tex, doc(body), "NOT003") == []


def test_indexed_forms_are_not_compared(tex):
    body = "Let $x_0$ denote the clean image and $x_T$ denote the pure noise sample."
    assert run(tex, doc(body), "NOT003") == []


def test_one_meaning_two_symbols(tex):
    body = "Let $\\eta$ denote the learning rate.\n\nWe write $\\alpha$ for brevity, where $\\alpha$ is the learning rate."
    f = run(tex, doc(body), "NOT004")
    assert len(f) == 1 and "$\\alpha$" in f[0].message and "$\\eta$" in f[0].message


def test_bold_styles_mixed(tex):
    body = "$\\mathbf{x} + \\mathbf{x} + \\bm{x}$ and $\\bm{W}\\boldsymbol{W}$"
    f = run(tex, doc(body), "NOT005")
    assert len(f) == 1 and "\\bm{x}" in f[0].message and "upright" in f[0].message


def test_operator_name_fonts_mixed(tex):
    body = "$\\mathrm{softmax}(z)$ and $\\operatorname{softmax}(z)$ but also $softmax(z)$"
    f = run(tex, doc(body), "NOT005")
    assert len(f) == 1 and "softmax" in f[0].message and "italic" in f[0].message


def test_transpose_and_variants(tex):
    body = "$W^\\top x$, $A^\\top$, $\\mathbf{v}^T$ and $\\epsilon$, $\\varepsilon$, $\\varepsilon$"
    f = run(tex, doc(body), "NOT006")
    assert {x.severity.value for x in f} == {"warning", "info"}
    assert any("^{T}" in x.message for x in f)


def test_macro_redefined_mid_document(tex):
    files = {
        "main.tex": PRE + "\\newcommand{\\vx}{\\mathbf{x}}\n\\begin{document}\n\\input{ch1}\n\\input{ch2}\n\\end{document}\n",
        "ch1.tex": "Chapter one uses $\\vx$.\n",
        "ch2.tex": "\\renewcommand{\\vx}{\\bm{x}}\nChapter two uses $\\vx$.\n",
    }
    f = run(tex, files, "NOT007")
    assert len(f) == 1 and f[0].location.file == "ch2.tex" and f[0].location.line == 1
    # overriding a template macro in the preamble is deliberate
    files["main.tex"] = files["main.tex"].replace("\\begin{document}", "\\renewcommand{\\vx}{\\bm{x}}\n\\begin{document}")
    files["ch2.tex"] = "Chapter two uses $\\vx$.\n"
    assert run(tex, files, "NOT007") == []


def test_mathbf_on_greek(tex):
    f = run(tex, doc("$\\mathbf{\\theta} + \\mathbf{\\Theta}$"), "NOT008")
    assert len(f) == 1 and "\\theta" in f[0].message
    assert run(tex, doc("$\\mathbf{\\theta}$", "\\usepackage{unicode-math}\n"), "NOT008") == []


def test_compound_terms_are_not_uses(tex):
    body = "We use $k$-means, top-$k$ accuracy, the $\\ell_2$ norm and report $R^2$."
    assert run(tex, doc(body), "NOT002") == []


# ----------------------------------------------------------------------------- multi-file projects


def test_multi_file_reading_order_and_locations(tex):
    files = {
        "thesis.tex": PRE + "\\begin{document}\n\\include{chapters/intro}\n\\input{chapters/method}\n\\end{document}\n",
        "chapters/intro.tex": "We study $\\lambda$ here.\n\n" + "Background words. " * 60 + "\n",
        "chapters/method.tex": "\n\nLet $\\lambda$ denote the regularization weight.\n",
        "chapters/standalone.tex": "\\documentclass{article}\n\\begin{document} test \\end{document}\n",
    }
    root = tex(files)
    d = load(root)
    assert d.path == root and list(d.tex_files)[0] == "thesis.tex"
    f = [x for x in check_document(root, Context()) if x.rule_id == "NOT001"]
    assert len(f) == 1
    assert f[0].location.file == "chapters/intro.tex" and f[0].location.line == 1
    assert "chapters/method.tex:3" in f[0].message
    assert str(f[0].location) == "chapters/intro.tex:1"


def test_large_document_is_fast(tex):
    import time

    chapter = "".join(
        f"Let $x_{{{i}}}$ denote the {i}-th input and $\\theta$ the parameters. "
        f"\\begin{{equation}} y_{{{i}}} = f_\\theta(x_{{{i}}}) + \\epsilon \\end{{equation}}\n\n"
        for i in range(400)
    )
    files = {"main.tex": PRE + "\\begin{document}\n" + "".join(f"\\input{{ch{c}}}\n" for c in range(20)) + "\\end{document}\n"}
    files.update({f"ch{c}.tex": chapter for c in range(20)})
    t = time.time()
    idx = build_index(load(tex(files)))
    assert time.time() - t < 10
    assert len(idx.symbols) > 3


# ----------------------------------------------------------------------------- table and CLI


def test_notation_table(tex, capsys):
    body = (
        "Let $x \\in \\mathbb{R}^d$ denote the input. We denote the learning rate by $\\eta$. "
        "The loss $\\mathcal{L}$ is minimized. Also $\\zeta$ appears."
    )
    root = tex(doc(body))
    rows = notation_rows(load(root))
    assert [(r["symbol"], r["meaning"]) for r in rows] == [
        ("x", "input"),
        ("\\eta", "learning rate"),
        ("\\mathcal{L}", "loss"),
    ]
    assert "\\zeta" in [r["symbol"] for r in notation_rows(load(root), include_undefined=True)]
    latex = render_table(rows, "latex")
    assert "\\begin{longtable}" in latex and "$\\eta$ & learning rate \\\\" in latex
    assert main(["notation", str(root), "--format", "json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out[0]["symbol"] == "x" and out[0]["defined_at"] == "main.tex:4"


def test_notation_rules_listed(capsys):
    main(["rules"])
    out = capsys.readouterr().out
    for i in range(1, 9):
        assert f"NOT00{i}" in out


def test_pdf_best_effort(pdf):
    p = pdf(
        [
            ["Let d denote the embedding dimension of each token."],
            ["In the analysis, let d denote the Euclidean distance between two points."],
        ]
    )
    f = [x for x in check_document(p, Context()) if x.rule_id.startswith("NOT")]
    assert [x.rule_id for x in f] == ["NOT003"] and f[0].location.page == 2


def test_pdf_we_denote_as_does_not_crash():
    # BERT (arXiv 1810.04805): "we denote X as Y" put the meaning in group 1 and crashed fold()
    from pathlib import Path

    from paper_preflight.model import Document
    from paper_preflight.notation.pdf import pdf_index

    text = (
        "Throughout this work, we denote input embedding asE, the final hidden vector of the special [CLS] token as "
        "C ∈ RH, and we denote the learning rate by η. More text."
    )
    idx = pdf_index(Document(Path("bert.pdf"), "pdf", pages=[text]))
    assert {k: v[0].meaning for k, v in idx.items()} == {"E": "input embedding", "η": "learning rate"}
