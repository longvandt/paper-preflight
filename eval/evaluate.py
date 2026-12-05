"""Measure blindlint on real papers.

Pipeline (each step reads the previous step's output, so you can rerun any of them):

    python eval/evaluate.py collect --per-venue 20   # find arXiv papers written with ICLR/NeurIPS/ICML templates
    python eval/evaluate.py build                    # download each arXiv PDF, rebuild the source in review mode
    python eval/evaluate.py run                      # run blindlint on both versions, write eval/results.md

Each paper gives a matched pair:

* ``with-authors.pdf`` is the PDF arXiv serves (camera-ready, author names on page 1). The anonymity
  checks should fire on it.
* ``anonymous.pdf`` is the same LaTeX source compiled with the template switched back to review mode
  (``\\iclrfinalcopy`` commented out, ``[final]``/``[preprint]``/``[accepted]`` dropped). This is the PDF the
  authors would have submitted for review, so the author-block check should stay silent on it.

Content checks (acknowledgements, links, emails, self-citations) can fire on either version for good reason:
an anonymous build of a camera-ready source still carries its acknowledgements and GitHub link. Those findings
are labelled by hand in ``eval/labels.csv`` as ``tp`` (a real leak an author would have to fix) or ``fp``.

PDFs and sources are downloaded into ``eval/work/`` (git-ignored) and never committed: arXiv licences differ by
paper. ``eval/manifest.csv`` pins the exact arXiv versions so anyone can rebuild the same set.

Requires a TeX installation with latexmk for the build step.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import json
import re
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORK = HERE / "work"
MANIFEST = HERE / "manifest.csv"
LABELS = HERE / "labels.csv"
RESULTS_JSON = HERE / "results.json"
RESULTS_MD = HERE / "results.md"

USER_AGENT = "blindlint-eval/0.1 (+https://github.com/longvandt/blindlint)"
ARXIV_DELAY = 3.5  # seconds between arXiv requests, per arXiv's API terms

# venue key -> (arXiv comment phrase, style file stem, blindlint venue)
VENUES = {
    "iclr2025": ('"ICLR 2025"', "iclr2025_conference", "iclr"),
    "neurips2024": ('"NeurIPS 2024"', "neurips_2024", "neurips"),
    "icml2024": ('"ICML 2024"', "icml2024", "icml"),
}

ANON_RULES_PAIR = ("ANON008", "ANON001")  # rules whose truth is known from which version a PDF is


# ----------------------------------------------------------------------------- helpers


_last_request = 0.0


def fetch(url: str, timeout: int = 120) -> bytes:
    global _last_request
    wait = ARXIV_DELAY - (time.time() - _last_request)
    if wait > 0:
        time.sleep(wait)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = r.read()
            _last_request = time.time()
            return data
        except Exception:  # noqa: BLE001 - retry any network error
            if attempt == 3:
                raise
            time.sleep(5 * (attempt + 1))
    raise RuntimeError("unreachable")


def read_manifest() -> list[dict]:
    with MANIFEST.open(newline="") as f:
        return list(csv.DictReader(f))


def extract_source(data: bytes, dest: Path) -> None:
    """arXiv e-prints are a gzipped tar, or a single gzipped .tex file."""
    dest.mkdir(parents=True, exist_ok=True)
    raw = gzip.decompress(data) if data[:2] == b"\x1f\x8b" else data
    try:
        with tarfile.open(fileobj=io.BytesIO(raw)) as tf:
            for m in tf.getmembers():
                p = Path(m.name)
                if p.is_absolute() or ".." in p.parts or not (m.isfile() or m.isdir()):
                    continue  # never write outside dest, never follow links
                tf.extract(m, dest, filter="data") if sys.version_info >= (3, 12) else tf.extract(m, dest)
    except tarfile.ReadError:
        (dest / "main.tex").write_bytes(raw)


def find_main_tex(src: Path, style: str) -> Path | None:
    for tex in sorted(src.rglob("*.tex")):
        text = tex.read_text(errors="replace")
        if re.search(r"^[^%\n]*\\documentclass", text, re.M) and re.search(
            r"^[^%\n]*\\usepackage\s*(\[[^\]]*\])?\s*\{[^}]*" + re.escape(style), text, re.M
        ):
            return tex
    return None


def to_review_mode(text: str, venue: str) -> tuple[str, int]:
    """Switch a camera-ready source back to the template's anonymous review mode. Returns (text, changes)."""
    _, style, _ = VENUES[venue]
    n = 0
    if venue.startswith("iclr"):
        text, n = re.subn(r"^([^%\n]*)\\iclrfinalcopy", r"\1% \\iclrfinalcopy", text, flags=re.M)

    def drop_options(m: re.Match) -> str:
        opts = [o.strip() for o in m.group(1).split(",")]
        keep = [o for o in opts if o and o.lower() not in ("final", "preprint", "accepted", "nonatbib_unused")]
        return "\\usepackage" + (f"[{','.join(keep)}]" if keep else "") + "{" + m.group(2) + "}"

    pat = re.compile(r"\\usepackage\s*\[([^\]]*)\]\s*\{(" + re.escape(style) + r"[^}]*)\}")
    text, k = pat.subn(drop_options, text)
    return text, n + k


# ----------------------------------------------------------------------------- collect


def cmd_collect(args: argparse.Namespace) -> None:
    rows = read_manifest() if MANIFEST.exists() else []
    have = {r["arxiv_id"] for r in rows}
    for venue, (phrase, style, _) in VENUES.items():
        kept = sum(r["venue"] == venue for r in rows)
        start = 0
        while kept < args.per_venue and start < 400:
            q = urllib.parse.urlencode({"search_query": f"co:{phrase}", "start": start, "max_results": 50, "sortBy": "relevance"})
            feed = ET.fromstring(fetch(f"https://export.arxiv.org/api/query?{q}"))
            ns = {"a": "http://www.w3.org/2005/Atom"}
            entries = feed.findall("a:entry", ns)
            if not entries:
                break
            start += len(entries)
            for e in entries:
                if kept >= args.per_venue:
                    break
                vid = e.find("a:id", ns).text.rsplit("/abs/", 1)[1]  # e.g. 2405.01234v2
                aid = re.sub(r"v\d+$", "", vid)
                if aid in have or "/" in aid:
                    continue
                title = " ".join(e.find("a:title", ns).text.split())
                src = WORK / vid / "src"
                try:
                    if not src.exists():
                        extract_source(fetch(f"https://arxiv.org/e-print/{vid}"), src)
                except Exception as exc:  # noqa: BLE001
                    print(f"  skip {vid}: source download failed ({exc})")
                    continue
                main = find_main_tex(src, style)
                if main is None:
                    print(f"  skip {vid}: no {style} template")
                    shutil.rmtree(WORK / vid, ignore_errors=True)
                    continue
                _, changes = to_review_mode(main.read_text(errors="replace"), venue)
                if changes == 0:
                    print(f"  skip {vid}: template not in camera-ready mode")
                    shutil.rmtree(WORK / vid, ignore_errors=True)
                    continue
                rows.append(
                    {"arxiv_id": aid, "version": vid, "venue": venue, "main_tex": str(main.relative_to(src)), "title": title}
                )
                have.add(aid)
                kept += 1
                print(f"  {venue} {kept}/{args.per_venue}: {vid} {title[:70]}")
                write_manifest(rows)
    write_manifest(rows)


def write_manifest(rows: list[dict]) -> None:
    with MANIFEST.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["arxiv_id", "version", "venue", "main_tex", "title"])
        w.writeheader()
        w.writerows(sorted(rows, key=lambda r: (r["venue"], r["arxiv_id"])))


# ----------------------------------------------------------------------------- build


def cmd_build(args: argparse.Namespace) -> None:
    if not shutil.which("latexmk"):
        sys.exit("latexmk not found: install TeX Live (e.g. texlive-latex-extra, texlive-science, latexmk).")
    for r in read_manifest():
        d = WORK / r["version"]
        pdf = d / "with-authors.pdf"
        if not pdf.exists():
            pdf.parent.mkdir(parents=True, exist_ok=True)
            pdf.write_bytes(fetch(f"https://arxiv.org/pdf/{r['version']}"))
        anon = d / "anonymous.pdf"
        if anon.exists():
            continue
        src = d / "src"
        if not src.exists():
            extract_source(fetch(f"https://arxiv.org/e-print/{r['version']}"), src)
        build = d / "build"
        shutil.rmtree(build, ignore_errors=True)
        shutil.copytree(src, build)
        main = build / r["main_tex"]
        text, _ = to_review_mode(main.read_text(errors="replace"), r["venue"])
        main.write_text(text)
        cmd = ["latexmk", "-pdf", "-f", "-interaction=nonstopmode", "-bibtex-cond", main.name]
        try:
            subprocess.run(cmd, cwd=main.parent, capture_output=True, timeout=args.timeout)
        except subprocess.TimeoutExpired:
            pass
        out = main.with_suffix(".pdf")
        if out.exists() and out.stat().st_size > 10_000:
            shutil.copy(out, anon)
            print(f"  built {r['version']}")
        else:
            print(f"  FAILED {r['version']} (see {main.with_suffix('.log')})")


# ----------------------------------------------------------------------------- run


def finding_key(paper: str, version: str, f: dict) -> str:
    h = hashlib.sha1(f"{f['rule']}|{f['message']}|{f.get('snippet') or ''}".encode()).hexdigest()[:10]
    return f"{paper}|{version}|{f['rule']}|{h}"


_EMAIL = re.compile(r"(?:\{[^{}]*\}|[\w.+-]+)\s*@\s*[\w-]+(?:\.[\w-]+)+")


def check(pdf: Path, venue: str) -> list[dict]:
    out = subprocess.run(
        [sys.executable, "-m", "blindlint", "check", str(pdf), "--venue", venue, "--format", "json", "--show-info"],
        capture_output=True,
        text=True,
        timeout=300,
    )
    data = json.loads(out.stdout or "{}")
    found = [f for fs in data.get("files", {}).values() for f in fs]
    for f in found:
        f["location"] = f"page {f['page']}" if f.get("page") else f.get("where")
    return found


def cmd_run(args: argparse.Namespace) -> None:
    labels = {}
    if LABELS.exists():
        with LABELS.open(newline="") as f:
            labels = {row["key"]: row for row in csv.DictReader(f)}
    results = []
    for r in read_manifest():
        _, _, pvenue = VENUES[r["venue"]]
        for version in ("with-authors", "anonymous"):
            pdf = WORK / r["version"] / f"{version}.pdf"
            if not pdf.exists():
                continue
            for f in check(pdf, pvenue):
                f = {k: f.get(k) for k in ("rule", "severity", "message", "snippet", "location")}
                # Don't republish people's email addresses from the papers.
                for k in ("message", "snippet"):
                    if f[k]:
                        f[k] = re.sub(r"\S*@\S*", "<email>", _EMAIL.sub("<email>", f[k]))
                results.append({"paper": r["arxiv_id"], "venue": r["venue"], "version": version, **f})
            results.append({"paper": r["arxiv_id"], "venue": r["venue"], "version": version, "rule": None})
    RESULTS_JSON.write_text(json.dumps(results, indent=1, ensure_ascii=False))

    # Unlabelled content findings go to labels.csv with an empty label, to fill in by hand.
    new = 0
    for f in results:
        if f["rule"] is None or f["rule"] in ANON_RULES_PAIR or not f["rule"].startswith("ANON") or f["version"] != "anonymous":
            continue
        key = finding_key(f["paper"], f["version"], f)
        if key not in labels:
            labels[key] = {
                "key": key,
                "label": "",
                "rule": f["rule"],
                "message": f["message"],
                "snippet": f.get("snippet") or "",
                "note": "",
            }
            new += 1
    with LABELS.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["key", "label", "rule", "message", "snippet", "note"])
        w.writeheader()
        w.writerows(sorted(labels.values(), key=lambda x: x["key"]))
    if new:
        print(f"{new} new findings to label in {LABELS.relative_to(HERE.parent)}")
    RESULTS_MD.write_text(report(results, labels))
    print(RESULTS_MD.read_text())


def pct(n: int, d: int) -> str:
    return f"{n}/{d} ({n / d:.0%})" if d else "0/0"


def report(results: list[dict], labels: dict) -> str:
    papers = defaultdict(set)  # version -> papers checked
    fired = defaultdict(set)  # (version, rule) -> papers
    for f in results:
        papers[f["version"]].add(f["paper"])
        if f["rule"]:
            fired[(f["version"], f["rule"])].add(f["paper"])
    pairs = papers["with-authors"] & papers["anonymous"]
    n = len(pairs)
    lines = [
        "# blindlint on real papers",
        "",
        f"{n} papers accepted at ICLR 2025, NeurIPS 2024 and ICML 2024, each checked twice: the camera-ready PDF "
        "from arXiv (authors shown) and the same LaTeX source rebuilt in the template's review mode (anonymous). "
        "Generated by `python eval/evaluate.py run`; the exact arXiv versions are pinned in `manifest.csv`.",
        "",
        "## Author block and metadata",
        "",
        "Here the right answer is known without reading anything: the camera-ready PDF shows the authors, the "
        "review-mode build does not.",
        "",
        "| Rule | Fires on camera-ready (should) | Fires on anonymous build (should not) |",
        "|---|---|---|",
    ]
    for rule in ANON_RULES_PAIR:
        pos = len(fired[("with-authors", rule)] & pairs)
        neg = len(fired[("anonymous", rule)] & pairs)
        lines.append(f"| {rule} | {pct(pos, n)} | {pct(neg, n)} |")
    lines += [
        "",
        "ANON001 reads the PDF's Author field. It only fires on camera-ready PDFs whose source fills that field "
        "(e.g. with `pdfusetitle`); the rest leave it empty, so it cannot fire more often than it does.",
        "",
        "## Content checks (hand-labelled)",
        "",
        "Every finding on the anonymous builds was read and labelled in `labels.csv`: `tp` if it is a real leak the "
        "authors would have had to remove before submitting, `fp` if it is harmless.",
        "",
        "| Rule | Findings | Papers | True | False | Precision |",
        "|---|---|---|---|---|---|",
    ]
    by_rule: dict[str, Counter] = defaultdict(Counter)
    rule_papers: dict[str, set] = defaultdict(set)
    leaky: set[str] = set()
    for f in results:
        if f["rule"] is None or f["rule"] in ANON_RULES_PAIR or f["version"] != "anonymous" or f["paper"] not in pairs:
            continue
        if not f["rule"].startswith("ANON"):
            continue
        lab = labels.get(finding_key(f["paper"], f["version"], f), {}).get("label", "")
        by_rule[f["rule"]][lab or "unlabelled"] += 1
        rule_papers[f["rule"]].add(f["paper"])
        if lab == "tp":
            leaky.add(f["paper"])
    for rule in ("ANON002", "ANON003", "ANON004", "ANON005"):
        c = by_rule[rule]
        total = sum(c.values())
        tp, fp = c["tp"], c["fp"]
        prec = f"{tp / (tp + fp):.0%}" if tp + fp else "n/a"
        extra = f" ({c['unlabelled']} unlabelled)" if c["unlabelled"] else ""
        lines.append(f"| {rule} | {total}{extra} | {len(rule_papers[rule])} | {tp} | {fp} | {prec} |")
    lines += [
        "",
        f"Switching the template to review mode is not enough: {pct(len(leaky), n)} of the anonymous builds still "
        "contain at least one real leak (an acknowledgements section, a link to the authors' GitHub, an email).",
        "",
        "## Page limits",
        "",
        "Camera-ready versions get one extra page, so the review-mode builds of camera-ready sources are expected "
        "to be one page over the submission limit. PAGE001 should report the same main-text length for both "
        "versions of a paper.",
        "",
    ]
    lengths: dict[str, dict] = defaultdict(dict)
    for f in results:
        if f["rule"] == "PAGE001" and f["paper"] in pairs:
            m = re.search(r"page (\d+) before|Main text is (\d+) of", f["message"])
            lengths[f["paper"]][f["version"]] = int(m.group(1) or m.group(2)) if m else None
    found = {v: sum(1 for p in pairs if lengths[p].get(v)) for v in ("with-authors", "anonymous")}
    same = sum(1 for p in pairs if lengths[p].get("anonymous") and lengths[p].get("anonymous") == lengths[p].get("with-authors"))
    both = sum(1 for p in pairs if lengths[p].get("anonymous") and lengths[p].get("with-authors"))
    lines += [
        f"* End of main text found: {pct(found['with-authors'], n)} camera-ready, {pct(found['anonymous'], n)} anonymous.",
        f"* Same length in both versions: {pct(same, both)} of the papers where both were found.",
        "",
    ]
    return "\n".join(lines)


def cmd_report(args: argparse.Namespace) -> None:
    with LABELS.open(newline="") as f:
        labels = {row["key"]: row for row in csv.DictReader(f)}
    RESULTS_MD.write_text(report(json.loads(RESULTS_JSON.read_text()), labels))
    print(RESULTS_MD.read_text())


# ----------------------------------------------------------------------------- main


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("collect")
    c.add_argument("--per-venue", type=int, default=20)
    b = sub.add_parser("build")
    b.add_argument("--timeout", type=int, default=240)
    sub.add_parser("run")
    sub.add_parser("report", help="rewrite results.md from results.json and labels.csv without checking again")
    args = p.parse_args()
    WORK.mkdir(exist_ok=True)
    {"collect": cmd_collect, "build": cmd_build, "run": cmd_run, "report": cmd_report}[args.cmd](args)


if __name__ == "__main__":
    main()
