import base64
import json
import threading
import urllib.request
from decimal import Decimal
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote

import pytest

from blindlint.api import run_check
from blindlint.cli import main
from blindlint.config import ConfigError, load_config
from blindlint.engine import check_document
from blindlint.numbers.latex import find_pfnums, find_pfresults, find_tables, first_cell_value
from blindlint.numbers.results import NumbersSettings, ResultSpec, load_registry, parse_csv, parse_text
from blindlint.numbers.tfevents import read_scalars
from blindlint.numbers.values import compare, consistent, parse_printed, to_decimal
from blindlint.registry import Context

DATA = Path(__file__).parent / "data"
PREAMBLE = "\\documentclass{article}\n\\providecommand{\\pfnum}[3][]{#3}\n\\providecommand{\\pfresults}[2][]{}\n"


def P(s):
    p = parse_printed(s)
    assert p is not None, s
    return p


def rules_of(findings, prefix="NUM"):
    return [f.rule_id for f in findings if f.rule_id.startswith(prefix)]


def check(path, results=(), **kw):
    ctx = Context(numbers=NumbersSettings(results=[ResultSpec(Path(r)) for r in results], **kw))
    return [f for f in check_document(path, ctx) if f.rule_id.startswith("NUM")]


# ----------------------------------------------------------------------------------------------- values


@pytest.mark.parametrize(
    "text,value,percent",
    [
        ("93.4", "93.4", False),
        ("93.40", "93.40", False),
        ("$93.4$\\%", "93.4", True),
        ("\\textbf{93.4}", "93.4", False),
        ("1{,}234.5", "1234.5", False),
        ("1,234", "1234", False),
        ("$-0.25$", "-0.25", False),
        ("−0.25", "-0.25", False),
        ("1.2e-3", "0.0012", False),
        ("$1.2 \\times 10^{-3}$", "0.0012", False),
        ("12\\,345", "12345", False),
    ],
)
def test_parse_printed(text, value, percent):
    p = P(text)
    assert p.value == Decimal(value) and p.percent is percent


@pytest.mark.parametrize("text", ["about 3", "93.4 $\\pm$ 0.2", "", "n/a", "1.2.3"])
def test_parse_printed_rejects(text):
    assert parse_printed(text) is None


def test_quantum_keeps_printed_digits():
    assert P("93.40").quantum == Decimal("0.01")
    assert P("93").quantum == Decimal("1")
    assert P("1.2e-3").quantum == Decimal("0.0001")


def test_to_decimal():
    assert to_decimal(0.1) == Decimal("0.1")  # not 0.1000000000000000055...
    assert to_decimal(True) is None and to_decimal(float("nan")) is None and to_decimal("93.4%") == Decimal("93.4")


@pytest.mark.parametrize(
    "printed,result,scale,kind",
    [
        ("93.4", "93.449", 1, "match"),
        ("93.5", "93.45", 1, "match"),  # half up
        ("93.4", "93.45", 1, "match"),  # half even is also accepted
        ("93.4", "0.93449", 100, "match"),
        ("93.40", "93.4", 1, "match"),
        ("93.4", "93.49", 1, "truncated"),
        ("93.5", "93.449", 1, "double-rounded"),
        ("93.6", "93.449", 1, "mismatch"),
        ("0.9", "0.88", 1, "match"),
    ],
)
def test_compare(printed, result, scale, kind):
    assert compare(P(printed), Decimal(result), Decimal(scale)).kind == kind


def test_compare_tolerance_and_scale_hint():
    assert compare(P("93.6"), Decimal("93.449"), tol=Decimal("0.2")).ok
    v = compare(P("93.4"), Decimal("0.934"))
    assert v.kind == "mismatch" and v.hint_scale == 100
    assert compare(P("0.93"), Decimal("93.4")).hint_scale == -100


def test_consistent():
    assert consistent(P("93.42"), P("93.4"))
    assert not consistent(P("93.5"), P("93.42"))
    assert consistent(P("93.4"), P("0.934"), Decimal(100), Decimal(1))
    assert consistent(P("93.4"), P("93.45"))  # 93.45 may round to 93.4 (half even)


# ---------------------------------------------------------------------------------------------- results


def test_json_flatten_and_named_lists():
    vals = parse_text(
        json.dumps(
            {"test": {"acc": 0.934, "name": "x"}, "runs": [{"model": "bert", "acc": 0.91}, {"model": "ours", "acc": 0.93}]}
        ),
        ".json",
    )
    assert vals["test.acc"] == Decimal("0.934")
    assert vals["runs.0.acc"] == Decimal("0.91") and vals["runs.ours.acc"] == Decimal("0.93")
    assert "test.name" not in vals


def test_jsonl_series():
    text = "\n".join(
        json.dumps({"step": i, "loss": loss, "eval": {"acc": a}})
        for i, (loss, a) in enumerate([(2.0, 0.5), (1.0, 0.8), (1.5, 0.7)])
    )
    vals = parse_text(text, ".jsonl")
    assert vals["loss"] == Decimal("1.5") and vals["loss.min"] == Decimal("1.0") and vals["eval.acc.max"] == Decimal("0.8")
    assert "step" not in vals


def test_csv_shapes():
    assert parse_csv("key,value\nacc,0.93\nf1,88.1%\n") == {"acc": Decimal("0.93"), "f1": Decimal("88.1")}
    tb = parse_csv("Wall time,Step,Value\n1,1,0.5\n2,2,0.75\n")
    assert tb[""] == Decimal("0.75") and tb["max"] == Decimal("0.75") and tb["min"] == Decimal("0.5")
    hist = parse_csv("Step,train/loss,val/acc\n1,2.0,0.5\n2,1.0,\n3,0.5,0.9\n")
    assert hist["val/acc"] == Decimal("0.9") and hist["train/loss.first"] == Decimal("2.0")
    wide = parse_csv("Name,State,acc,f1\nbert,finished,0.91,0.8\nours,finished,0.93,0.85\n")
    assert wide["ours.acc"] == Decimal("0.93") and "ours.State" not in wide
    assert parse_csv("model;acc\nbert;0.9\n") == {"bert.acc": Decimal("0.9")}
    assert parse_text("a\tb\nx\t1.5\n", ".tsv") == {"x.b": Decimal("1.5")}


def test_tensorboard_event_file():
    scalars = read_scalars(DATA / "tb_run" / "events.out.tfevents.fixture")
    assert scalars["train/loss"] == [(1, 2.5), (2, 1.25), (3, 0.875)]
    assert scalars["eval/acc"][1] == (2, 0.9345)  # float32 read back as the shortest decimal
    assert scalars["eval/bleu"] == [(3, 27.31)]  # tensor_content, double


def test_registry_prefixes_and_lookup(tmp_path):
    (tmp_path / "main.json").write_text('{"test": {"acc": 0.93}, "baselines": [{"name": "bert", "acc": 0.9}]}')
    (tmp_path / "abl.json").write_text('{"test": {"acc": 0.91}, "only": 1}')
    reg = load_registry([ResultSpec(tmp_path / "main.json"), ResultSpec(tmp_path / "abl.json")])
    assert reg.lookup("main.test.acc")[0].value == Decimal("0.93")
    assert reg.lookup("only")[0].key == "abl.only"  # unique without its prefix
    entry, cands = reg.lookup("test.acc")
    assert entry is None and {c.key for c in cands} == {"main.test.acc", "abl.test.acc"}
    assert reg.lookup("bert.acc")[0].key == "main.baselines.bert.acc"  # unique tail
    assert reg.lookup("MAIN.TEST.ACC")[0].key == "main.test.acc"
    assert "main.test.acc" in reg.suggest("main.test.acc5")


def test_registry_folder_and_problems(tmp_path):
    (tmp_path / "runs" / "seed1").mkdir(parents=True)
    (tmp_path / "runs" / "seed1" / "metrics.json").write_text('{"acc": 0.9}')
    (tmp_path / "bad.json").write_text("{nope")
    reg = load_registry(
        [
            ResultSpec(tmp_path / "runs"),
            ResultSpec(tmp_path / "bad.json"),
            ResultSpec(tmp_path / "gone.csv"),
            ResultSpec(DATA, prefix="d"),
        ]
    )
    assert reg.lookup("runs.seed1.metrics.acc")[0].value == Decimal("0.9")
    assert reg.lookup("d.tb_run.eval/acc.max")[0].value == Decimal("0.9345")
    msgs = " ".join(p.message for p in reg.problems)
    assert "bad.json" in msgs and "gone.csv" in msgs


# ------------------------------------------------------------------------------------------------ latex


def test_find_pfnums_and_options():
    src = r"a \pfnum[scale=100]{main.acc}{93.4}\% b \pfnum{f1}{\textbf{88.1}} c \pfnum[percent]{x}{1{,}234} d \pfnum[foo]{y}{1} e \pfnum{z}{n/a}"
    ns = find_pfnums("main.tex", src)
    assert [n.key for n in ns] == ["main.acc", "f1", "x", "y", "z"]
    assert ns[0].scale == 100 and ns[0].printed.value == Decimal("93.4")
    assert ns[1].printed.value == Decimal("88.1") and ns[2].scale == 100 and ns[2].printed.value == 1234
    assert "unknown" in ns[3].error and "not a single number" in ns[4].error


def test_find_pfresults():
    rs = find_pfresults("m.tex", r"\pfresults{a.json, b.csv} \pfresults[runs]{runs/}")
    assert [(r.path, r.prefix) for r in rs] == [("a.json", None), ("b.csv", None), ("runs/", "runs")]


def test_find_tables_cells():
    src = r"""\begin{tabular*}{\linewidth}{@{}l c c@{}}
\toprule
\multicolumn{2}{c}{Model} & F1 \\ \midrule
BERT & 91.2 & 85.3 $\pm$ 0.2 \\[2pt]
\cmidrule(lr){2-3}
Ours & \textbf{93.4} & 88.1 \\
\end{tabular*}"""
    (t,) = find_tables("m.tex", src)
    rows = {}
    for c in t.cells:
        rows.setdefault(c.row, {})[c.col] = c.text.strip()
    assert rows[0][2] == "F1" and rows[1][1] == "91.2" and rows[2][1] == r"\textbf{93.4}"
    assert first_cell_value(rows[1][2])[1].value == Decimal("85.3")
    assert all("0.5" not in c.text for c in t.cells)  # column spec skipped


# ------------------------------------------------------------------------------------------------ rules


@pytest.fixture
def paper(tex):
    def _make(body, results=None, abstract=""):
        files = {
            "main.tex": PREAMBLE
            + "\\begin{document}\n"
            + (f"\\begin{{abstract}}\n{abstract}\n\\end{{abstract}}\n" if abstract else "")
            + body
            + "\n\\end{document}\n"
        }
        for name, content in (results or {}).items():
            files[name] = content if isinstance(content, str) else json.dumps(content)
        return _make.root(files)

    _make.root = tex
    return _make


RESULTS = {"results/main.json": {"test": {"acc": 0.93449, "f1": 0.8812}, "baselines": [{"name": "bert", "acc": 0.912}]}}


def test_clean_paper_has_no_findings(paper):
    root = paper(
        "\\pfresults{results/main.json}\nAcc \\pfnum[scale=100]{test.acc}{93.4}\\%, F1 \\pfnum{test.f1}{0.881}, "
        "BERT \\pfnum[scale=100]{bert.acc}{91.2}, again \\pfnum[scale=100]{main.test.acc}{93.45}.",
        RESULTS,
    )
    assert check(root) == []


def test_mismatch_unknown_and_rounding(paper):
    root = paper(
        "\\pfresults{results/main.json}\n"
        "\\pfnum{test.f1}{0.89}\n"  # NUM001
        "\\pfnum{test.acc}{93.4}\n"  # NUM001 with scale hint
        "\\pfnum{test.acc5}{1.0}\n"  # NUM002 with suggestion
        "\\pfnum[scale=100]{test.f1}{88.2}\n"  # NUM003 double rounded? 88.12 -> 88.1; 88.2 is a mismatch
        "\\pfnum[scale=100]{bert.acc}{91.1}\n",  # 91.2 expected; truncation would be 91.2 too, so mismatch
        RESULTS,
    )
    fs = check(root)
    by = {}
    for f in fs:
        by.setdefault(f.rule_id, []).append(f)
    assert len(by["NUM001"]) == 4
    f1 = next(f for f in by["NUM001"] if "0.89" in f.message)
    assert "0.8812" in f1.message and "0.88" in f1.message and f1.location.line == 6 and f1.location.file == "main.tex"
    hint = next(f for f in by["NUM001"] if "93.4" in f.message).hint
    assert "scale=100" in hint
    assert "main.test.acc" in by["NUM002"][0].hint


def test_truncated_and_double_rounded(paper):
    root = paper(
        "\\pfresults{r.json}\n\\pfnum{a}{93.4}\n\\pfnum{b}{93.5}",
        {"r.json": {"a": 93.49, "b": 93.449}},
    )
    fs = check(root)
    assert sorted(rules_of(fs)) == ["NUM003", "NUM003"]
    assert any("cuts off" in f.message for f in fs) and any("rounded twice" in f.message for f in fs)


def test_tolerance_option_and_setting(paper):
    root = paper("\\pfresults{r.json}\n\\pfnum[tol=0.2]{a}{93.6} \\pfnum{b}{10.1}", {"r.json": {"a": 93.449, "b": 10.0}})
    assert rules_of(check(root)) == ["NUM001"]
    assert check(root, tolerance=Decimal("0.1")) == []


def test_same_key_printed_two_ways_without_results(paper):
    root = paper("\\pfnum{acc}{93.4} and \\pfnum{acc}{93.42} and \\pfnum{acc}{93.5} and \\pfnum[scale=100]{acc}{0.935}")
    fs = check(root)
    assert rules_of(fs).count("NUM004") == 2
    assert "NUM008" in rules_of(fs)  # warning: nothing to check the values against
    warn = next(f for f in fs if f.rule_id == "NUM008")
    assert warn.severity.value == "warning" and "no result files" in warn.message


def test_missing_and_unreadable_result_files(paper):
    root = paper("\\pfresults{results/nope.json}\n\\pfresults{bad.json}\n\\pfnum{a}{1.0} \\pfnum{b}{x}", {"bad.json": "{oops"})
    fs = check(root)
    msgs = [f.message for f in fs if f.rule_id == "NUM008"]
    assert any("results/nope.json" in m for m in msgs)
    assert any("bad.json" in m and "could not read" in m for m in msgs)
    assert any("not a single number" in m for m in msgs)
    assert all(f.severity.value == "error" for f in fs if f.rule_id == "NUM008")


def test_results_from_cli_style_settings(paper, tmp_path):
    other = tmp_path / "elsewhere.csv"
    other.write_text("metric,value\nacc,0.93449\n")
    root = paper("\\pfnum[scale=100]{acc}{93.4} \\pfnum[scale=100]{elsewhere.acc}{93.5}")
    fs = check(root, results=[other])
    assert rules_of(fs) == ["NUM003"]


TABLE = r"""
\begin{table}\begin{tabular}{lcc}
\toprule Model & Acc & F1 \\ \midrule
BERT & \pfnum[scale=100]{bert.acc}{91.2} & 85.33 \\
RoBERTa & 92.1 & 86.10 \\
X & 90.1 & 84.21 \\
Y & 89.3 & 83.05 \\
Ours & \textbf{93.4} & 88.1 \\
\bottomrule\end{tabular}\end{table}
"""


def test_untraced_table_numbers_and_mixed_decimals(paper):
    root = paper("\\pfresults{results/main.json}" + TABLE, RESULTS)
    fs = check(root)
    num5 = [f for f in fs if f.rule_id == "NUM005"]
    assert len(num5) == 1 and "9 number(s)" in num5[0].message and num5[0].location.line == 8
    num7 = [f for f in fs if f.rule_id == "NUM007"]
    assert len(num7) == 1 and "Column 3" in num7[0].message and "88.1" in num7[0].message and num7[0].location.line == 12


def test_mixed_decimals_skips_headers_settings_and_extra_digits(paper):
    header = r"""\begin{tabular}{lcccc}
\toprule & \multicolumn{2}{c}{Temp $0.6$} & 0.3-0.7 & x \\ \midrule
A & 1.25 & \textbf{1.50}$^\dagger$ & 3.10 $\pm$ 0.2 & 1.234 \\
B & 2.50 & \cellcolor[rgb]{0.9,0.9,0.9} 2.25 & 3.20 & 1.20 \\
C & 3.75 & 3.10 & 3.30 & 1.30 \\
D & 4.00 & 4.20 & $\approx 3.4$ & 1.40 \\
\bottomrule\end{tabular}"""
    assert "NUM007" not in rules_of(check(paper(header)))
    settings = header.replace("A & 1.25", "Learning rate & 1.25").replace("4.20", "4.2")
    assert "NUM007" not in rules_of(check(paper(settings)))
    assert "NUM007" in rules_of(check(paper(header.replace("4.20", "4.2"))))


def test_pure_cell_value():
    from blindlint.numbers.latex import pure_cell_value

    assert pure_cell_value(r"\textbf{93.4} $\pm$ 0.2").value == Decimal("93.4")
    assert pure_cell_value(r"\underline{57.4}$^{*}$").value == Decimal("57.4")
    assert pure_cell_value(r"$-42.2$").value == Decimal("-42.2")
    for t in ["Logit temp $0.6$", "0.3-0.7", r"$\approx 0.1$", "n/a", "-"]:
        assert pure_cell_value(t) is None, t


def test_untraced_tables_only_when_opted_in(paper):
    root = paper(TABLE.replace("\\pfnum[scale=100]{bert.acc}{91.2}", "91.2"))
    assert "NUM005" not in rules_of(check(root))
    assert "NUM005" in rules_of(check(root, require_tables=True))


def test_abstract_vs_body_tex(paper):
    body = "Table: Ours 93.42 and BERT 91.20. We also improve by 2.3 points. F1 88.10."
    abstract = (
        "We reach 93.5\\% accuracy, 88.1 F1, a 4.71x speedup, improvements by 12.3\\%, "
        "and 0.912 for BERT and an unrelated 47.11 score."
    )
    fs = check(paper(body, abstract=abstract))
    num6 = [f for f in fs if f.rule_id == "NUM006"]
    assert len(num6) == 1, [f.message for f in num6]
    assert "93.5" in num6[0].message and "93.42" in num6[0].message and num6[0].location.line == 6


def test_abstract_pfnum_counts_as_printed_value(paper):
    root = paper("Table: 93.42.", abstract="We reach \\pfnum{acc}{93.4}\\% accuracy.")
    assert "NUM006" not in rules_of(check(root))


def test_abstract_vs_body_pdf(pdf):
    p = pdf(
        [
            [
                "Anonymous Authors",
                "Abstract",
                "Our method reaches 76.4% top-1 accuracy on ImageNet,",
                "and 0.8812 AUROC.",
                "1 Introduction",
                "Vision models matter.",
            ],
            ["Table 1: Top-1 accuracy. Ours 76.25 Baseline 74.10 AUROC 88.12"],
        ]
    )
    fs = check(p)
    assert [f.rule_id for f in fs] == ["NUM006"]
    assert "76.4" in fs[0].message and "76.25" in fs[0].message and fs[0].location.page == 1


# ------------------------------------------------------------------------------------- config, CLI, API


def test_config_numbers_section(tmp_path):
    cfg = tmp_path / "blindlint.toml"
    cfg.write_text(
        '[numbers]\nresults = ["r/main.json", { path = "runs", prefix = "" }]\ntolerance = 0.05\nrequire_tables = true\n'
    )
    c = load_config(cfg).numbers
    assert [s.path for s in c.results] == [tmp_path / "r/main.json", tmp_path / "runs"]
    assert c.results[1].prefix == "" and c.tolerance == Decimal("0.05") and c.require_tables
    for bad in ["[numbers]\nresult = []\n", "[numbers]\ntolerance = -1\n", "[numbers]\nresults = [1]\n", "numbers = 3\n"]:
        cfg.write_text(bad)
        with pytest.raises(ConfigError):
            load_config(cfg)


def test_cli_results_flag_and_exit_code(paper, tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    r = tmp_path / "res.json"
    r.write_text('{"acc": 0.5}')
    root = paper("\\pfnum{acc}{0.5}")
    assert main(["check", str(root), "--results", str(r)]) == 0
    r.write_text('{"acc": 0.6}')
    assert main(["check", str(root), "--results", str(r)]) == 1
    assert "NUM001" in capsys.readouterr().out


def test_cli_numbers_keys_and_latex(capsys):
    assert main(["numbers", "keys", str(DATA / "tb_run"), "--grep", "bleu.max"]) == 0
    out = capsys.readouterr().out
    assert "tb_run.eval/bleu.max" in out and "27.31" in out
    assert main(["numbers", "latex"]) == 0
    assert "\\providecommand{\\pfnum}[3][]{#3}" in capsys.readouterr().out
    assert main(["numbers", "keys", "missing.json"]) == 2


def _upload(name, data: bytes):
    return {"name": name, "b64": base64.b64encode(data).decode()}


def test_api_uploaded_results_match_pfresults_by_name():
    tex = (PREAMBLE + "\\pfresults{results/main.json}\\begin{document}\\pfnum{acc}{0.94}\\end{document}").encode()
    out = run_check(tex, "main.tex", {"results": [_upload("main.json", b'{"acc": 0.93}')]})
    rules = [f["rule"] for f in out["findings"]]
    assert rules == ["NUM001"]  # no NUM008: main.json was uploaded
    out = run_check(tex, "main.tex", {})
    assert "NUM008" in [f["rule"] for f in out["findings"]]


def test_ui_server_accepts_results_in_front_of_the_file():
    from blindlint.ui import Handler

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        tex = (PREAMBLE + "\\begin{document}\\pfnum{acc}{0.94}\\end{document}").encode()
        head = json.dumps([_upload("r.json", b'{"acc": 0.93}')]).encode()
        req = urllib.request.Request(
            f"http://127.0.0.1:{srv.server_address[1]}/api/check",
            data=head + tex,
            headers={"X-Filename": quote("main.tex"), "X-Options": quote("{}"), "X-Results-Length": str(len(head))},
            method="POST",
        )
        with urllib.request.urlopen(req) as r:
            data = json.loads(r.read())
        assert [f["rule"] for f in data["findings"]] == ["NUM001"]
    finally:
        srv.shutdown()
        srv.server_close()
