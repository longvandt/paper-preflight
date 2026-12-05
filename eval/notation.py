"""Measure the notation checks (NOT001-NOT008) on real LaTeX sources.

    python eval/notation.py fetch   # download the arXiv sources of the papers in manifest.csv plus three theses
    python eval/notation.py run     # run the notation rules, write eval/notation_results.md and .json

Sources go to ``eval/work/src/`` (git-ignored; arXiv licences differ by paper). Every warning was read and
labelled by hand in ``eval/notation_labels.csv``: ``tp`` if an author would want to know (a real inconsistency or a
symbol really used before it is introduced), ``fp`` if not, ``unsure`` when it depends on reading the maths
closely. NOT002 (never defined) is an informational summary and is counted, not labelled.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import sys
import tarfile
import time
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE / "work" / "src"
MANIFEST = HERE / "manifest.csv"
LABELS = HERE / "notation_labels.csv"
RESULTS_JSON = HERE / "notation_results.json"
RESULTS_MD = HERE / "notation_results.md"
USER_AGENT = "blindlint-eval/0.1 (+https://github.com/longvandt/blindlint)"
ARXIV_DELAY = 3.5

# Long multi-file documents: PhD theses on arXiv with full LaTeX sources (found 2026-12-04 with the query
# abs:"PhD thesis" AND cat:cs.LG).
THESES = {
    "2110.01430v1": "Causality and Generalizability: Identifiability and Learning Methods",
    "2208.13880v1": "Inference and Optimization for Engineering and Physical Systems",
    "2508.18001v1": "A Novel Framework for Uncertainty Quantification via Proper Scores for Classification and Beyond",
}


def papers() -> list[dict]:
    with MANIFEST.open() as f:
        rows = [dict(r, kind="paper") for r in csv.DictReader(f)]
    rows += [{"version": v, "title": t, "kind": "thesis", "main_tex": ""} for v, t in THESES.items()]
    return rows


def fetch(_args) -> None:
    SRC.mkdir(parents=True, exist_ok=True)
    for p in papers():
        out = SRC / p["version"]
        if out.is_dir():
            continue
        req = urllib.request.Request(f"https://arxiv.org/e-print/{p['version']}", headers={"User-Agent": USER_AGENT})
        data = urllib.request.urlopen(req, timeout=120).read()
        tmp = out.with_suffix(".tmp")
        tmp.mkdir(exist_ok=True)
        try:
            with tarfile.open(fileobj=io.BytesIO(data)) as tf:
                tf.extractall(tmp, filter="data")
        except tarfile.TarError:
            import gzip

            (tmp / "main.tex").write_bytes(gzip.decompress(data))
        tmp.rename(out)
        print("fetched", p["version"], file=sys.stderr)
        time.sleep(ARXIV_DELAY)


def label_key(version: str, rule: str, file: str, line, message: str) -> tuple:
    return (version, rule, file, str(line or ""), message[:60])


def load_labels() -> dict[tuple, tuple[str, str]]:
    if not LABELS.exists():
        return {}
    with LABELS.open() as f:
        return {
            label_key(r["version"], r["rule"], r["file"], r["line"], r["message"]): (r["label"], r["note"])
            for r in csv.DictReader(f)
        }


def run(args) -> None:
    sys.path.insert(0, str(HERE.parent / "src"))
    from blindlint.loaders import load
    from blindlint.notation.analyze import get_index
    from blindlint.registry import Context, all_rules

    rules = [r for r in all_rules() if r.module == "notation"]
    labels = load_labels()
    results = []
    for p in papers():
        root = SRC / p["version"]
        if not root.is_dir():
            print("missing", p["version"], "(run fetch first)", file=sys.stderr)
            continue
        main = root / p["main_tex"] if p.get("main_tex") and (root / p["main_tex"]).is_file() else root
        t = time.perf_counter()
        doc = load(main)
        idx = get_index(doc)
        findings = [f for r in rules for f in r.run(doc, Context())]
        secs = time.perf_counter() - t
        out = []
        for f in findings:
            lab = labels.get(label_key(p["version"], f.rule_id, f.location.file, f.location.line, f.message))
            out.append(
                {
                    "rule": f.rule_id,
                    "severity": f.severity.value,
                    "file": f.location.file,
                    "line": f.location.line,
                    "message": f.message,
                    "label": lab[0] if lab else "",
                    "note": lab[1] if lab else "",
                }
            )
        results.append(
            {
                "version": p["version"],
                "kind": p["kind"],
                "title": p["title"],
                "files": len(doc.tex_files),
                "chars": len(idx.flat.text),
                "symbols": sum(1 for s in idx.symbols.values() if s.uses),
                "seconds": round(secs, 3),
                "findings": out,
            }
        )
    RESULTS_JSON.write_text(json.dumps(results, indent=1, ensure_ascii=False) + "\n")
    if args.write_labels:
        write_label_template(results, labels)
    RESULTS_MD.write_text(report(results))
    print(RESULTS_MD.read_text())


def write_label_template(results, labels) -> None:
    rows = []
    for r in results:
        for f in r["findings"]:
            if f["rule"] == "NOT002":
                continue
            key = label_key(r["version"], f["rule"], f["file"], f["line"], f["message"])
            lab = labels.get(key, ("", ""))
            rows.append([r["version"], f["rule"], f["file"], f["line"] or "", f["message"], lab[0], lab[1]])
    with LABELS.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["version", "rule", "file", "line", "message", "label", "note"])
        w.writerows(rows)


def report(results) -> str:
    from blindlint.registry import all_rules

    names = {r.id: r.name for r in all_rules()}
    n_papers = sum(1 for r in results if r["kind"] == "paper")
    n_theses = sum(1 for r in results if r["kind"] == "thesis")
    lines = [
        "# Notation checks on real LaTeX sources",
        "",
        f"{n_papers} papers accepted at ICLR 2025, NeurIPS 2024 and ICML 2024 (the same set as `results.md`) and "
        f"{n_theses} PhD theses, all from their arXiv LaTeX sources. Generated by `python eval/notation.py run`.",
        "",
        "Every warning was read and labelled by hand in `notation_labels.csv`: **true** if an author would want to know "
        "(a real inconsistency, or a symbol used well before it is introduced), **false** if not, **unsure** when it "
        "depends on reading the maths closely. Precision counts unsure as half.",
        "",
        "| Rule | Check | Warnings | Papers | True | False | Unsure | Precision |",
        "|---|---|---|---|---|---|---|---|",
    ]
    per = defaultdict(Counter)
    docs = defaultdict(set)
    for r in results:
        for f in r["findings"]:
            if f["severity"] == "info":
                continue
            per[f["rule"]][f["label"] or "unlabelled"] += 1
            per[f["rule"]]["n"] += 1
            docs[f["rule"]].add(r["version"])
    for rid in sorted(names):
        if not rid.startswith("NOT") or rid == "NOT002":
            continue
        c = per.get(rid, Counter())
        tp, fp, un = c["tp"], c["fp"], c["unsure"]
        judged = tp + fp + un
        prec = f"{(tp + un / 2) / judged:.0%}" if judged else "n/a"
        lines.append(f"| {rid} | {names[rid]} | {c['n']} | {len(docs[rid])} | {tp} | {fp} | {un} | {prec} |")
    total = Counter()
    for c in per.values():
        total.update(c)
    judged = total["tp"] + total["fp"] + total["unsure"]
    if judged:
        lines.append(
            f"| all | | {total['n']} | | {total['tp']} | {total['fp']} | {total['unsure']} | "
            f"{(total['tp'] + total['unsure'] / 2) / judged:.0%} |"
        )
    notes = [f for r in results for f in r["findings"] if f["rule"] == "NOT002"]
    with_notes = sum(1 for r in results if any(f["rule"] == "NOT002" for f in r["findings"]))
    import re

    counts = [int(m.group(1)) for f in notes if (m := re.match(r"(\d+) symbol", f["message"]))]
    lines += [
        "",
        f"NOT002 (never defined) is a note, not a warning: it lists symbols that no sentence introduces. It appeared on "
        f"{with_notes}/{len(results)} documents, median {sorted(counts)[len(counts) // 2] if counts else 0} symbols each. "
        "Many are standard in their field (σ for a standard deviation, n for a sample size); the list is for the "
        "author to skim, and `blindlint notation --all` shows them in a table.",
        "",
        "## Speed and size",
        "",
        "| Document | Files | Characters | Symbols | Seconds |",
        "|---|---|---|---|---|",
    ]
    for r in sorted(results, key=lambda r: -r["chars"])[:6]:
        lines.append(f"| {r['version']} ({r['kind']}) | {r['files']} | {r['chars']:,} | {r['symbols']} | {r['seconds']:.2f} |")
    secs = sorted(r["seconds"] for r in results)
    lines += [
        "",
        f"Median {secs[len(secs) // 2]:.2f} s per document, slowest {secs[-1]:.2f} s (one CPU core, Python 3.11).",
        "",
        "## What the false positives look like",
        "",
    ]
    fps = [(r["version"], f) for r in results for f in r["findings"] if f["label"] == "fp"]
    seen_notes = set()
    for version, f in fps:
        if f["note"] and f["note"] not in seen_notes:
            seen_notes.add(f["note"])
            lines.append(f"- {f['rule']}: {f['note']} ({version})")
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("fetch")
    r = sub.add_parser("run")
    r.add_argument("--write-labels", action="store_true", help="rewrite notation_labels.csv with the current warnings")
    args = ap.parse_args()
    {"fetch": fetch, "run": run}[args.cmd](args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
