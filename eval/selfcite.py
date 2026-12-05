"""How often do published papers cite their own authors? The norm behind CITE009.

Takes two samples from OpenAlex: the 59 ML papers of the eval corpus (manifest.csv) and a random sample of
computer-science journal and conference papers from 2023-2024. For each paper, counts the share of its references
that have at least one author in common with it, using the same name matching that blindlint uses on
reference lists (selfcite.py), not OpenAlex's author IDs.

    python eval/selfcite.py      # writes eval/selfcite.md and eval/selfcite.json (about 900 OpenAlex requests)
"""

from __future__ import annotations

import csv
import json
import statistics
from pathlib import Path
from urllib.parse import urlencode

from related import get  # same cached fetch as the related-work test

from blindlint.citations import related as R
from blindlint.citations.refs import Reference
from blindlint.citations.selfcite import names_from_identity, self_citations
from blindlint.citations.sources import Request, Settings
from blindlint.model import Location

HERE = Path(__file__).parent
SAMPLE = 400
SEED = 7


def ratio(paper: R.Work, refs: list[R.Work]) -> tuple[float, int, int] | None:
    names = names_from_identity(paper.authors)
    if not names or len(refs) < 10:
        return None
    rs = [Reference(raw="", location=Location("x"), label=w.id, author_text=" and ".join(w.authors)) for w in refs]
    sc = self_citations(rs, names)
    return sc.ratio, len(sc.self_refs), sc.total


def references_of(paper: R.Work, s: Settings) -> list[R.Work]:
    out: list[R.Work] = []
    for req in R.resolve_requests([], paper.references, s):
        out.extend(R.parse_works(get(req)))
    return out


def corpus_papers(s: Settings) -> list[R.Work]:
    out = []
    for row in csv.DictReader(open(HERE / "manifest.csv")):
        ws = R.parse_works(get(R.resolve_requests([f"10.48550/arxiv.{row['arxiv_id']}"], [], s)[0]))
        out.extend(ws[:1])
    return out


def cs_sample(s: Settings) -> list[R.Work]:
    out: list[R.Work] = []
    page = 1
    while len(out) < SAMPLE:
        q = urlencode(
            {
                "filter": "primary_topic.field.id:fields/17,publication_year:2023-2024,type:article,"
                "referenced_works_count:>14,authors_count:<16",
                "sample": SAMPLE,
                "seed": SEED,
                "per_page": 200,
                "page": page,
                "select": R.SELECT_WORK,
            }
        )
        got = R.parse_works(get(Request("OpenAlex", "https://api.openalex.org/works?" + q, 0.2)))
        if not got:
            break
        out.extend(got)
        page += 1
    return out[:SAMPLE]


def pct(xs: list[float], p: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(p * len(xs)))]


def main() -> None:
    s = Settings()
    stats = {}
    for name, papers in (
        ("ML corpus (ICLR 2025, NeurIPS 2024, ICML 2024)", corpus_papers(s)),
        ("CS 2023-2024 sample", cs_sample(s)),
    ):
        rows = []
        for p in papers:
            r = ratio(p, references_of(p, s))
            if r:
                rows.append({"id": p.id, "ratio": r[0], "self": r[1], "refs": r[2]})
        xs = [r["ratio"] for r in rows]
        stats[name] = {
            "papers": len(rows),
            "median": statistics.median(xs),
            "mean": statistics.mean(xs),
            "p75": pct(xs, 0.75),
            "p90": pct(xs, 0.90),
            "p95": pct(xs, 0.95),
            "none": sum(1 for x in xs if x == 0) / len(xs),
            "rows": rows,
        }
        print(name, {k: v for k, v in stats[name].items() if k != "rows"}, flush=True)
    (HERE / "selfcite.json").write_text(json.dumps(stats, indent=1))
    lines = [
        "# Self-citation in published papers",
        "",
        "Share of a paper's references that list at least one of its own authors, matched by name as blindlint",
        f"does. Reference lists and author names come from OpenAlex. The CS sample is {SAMPLE} random articles whose main",
        f"field is computer science (OpenAlex `sample`, seed {SEED}) with 15 or more references and fewer than 16 authors.",
        "",
        "| sample | papers | no self-citation | median | mean | 75th pct | 90th pct | 95th pct |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for name, st in stats.items():
        lines.append(
            f"| {name} | {st['papers']} | {st['none']:.0%} | {st['median']:.1%} | {st['mean']:.1%} | {st['p75']:.1%} "
            f"| {st['p90']:.1%} | {st['p95']:.1%} |"
        )
    (HERE / "selfcite.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
