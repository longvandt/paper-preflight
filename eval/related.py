"""Leave-one-out test of the missing-related-work suggestions (CITE008) on the eval corpus.

For each paper in manifest.csv, take its reference list from OpenAlex, hide one reference at a time, and see whether
the suggestions computed from the remaining references bring it back in the top 5 or top 10. A hidden reference
that comes back is one the method would have suggested had the authors forgotten it.

    python eval/related.py            # writes eval/related.md and eval/related.json (about 200 OpenAlex requests)

The citing-papers query is made once per paper with all references as seeds; a hidden reference shows up as a
coupled candidate if it cites the others, exactly as it would without it in the seed list.
"""

from __future__ import annotations

import csv
import json
import sys
import time
import urllib.request
from pathlib import Path

from blindlint.citations import related as R
from blindlint.citations.http import user_agent
from blindlint.citations.sources import Response, Settings

HERE = Path(__file__).parent
LABELS = {
    "both": "co-citation + 0.6 × coupling (shipped)",
    "cocitation": "co-citation only",
    "coupling": "coupling only",
    "both_equal": "co-citation + coupling",
}


CACHE = HERE / "work" / "openalex"


def get(req) -> Response:
    import hashlib

    f = CACHE / (hashlib.sha256(req.url.encode()).hexdigest()[:24] + ".json")
    if f.is_file():
        return Response(200, f.read_text())
    r = _get(req)
    if r.status == 200:
        CACHE.mkdir(parents=True, exist_ok=True)
        f.write_text(r.body)
    return r


def _get(req) -> Response:
    for attempt in range(4):
        try:
            r = urllib.request.urlopen(urllib.request.Request(req.url, headers={"User-Agent": user_agent()}), timeout=60)
            time.sleep(0.15)
            return Response(r.status, r.read().decode())
        except Exception as e:  # noqa: BLE001
            time.sleep(2 + 3 * attempt)
            err = str(e)
    print("failed", req.url[:120], err, file=sys.stderr)
    return Response(0, "")


VARIANTS = {"both": (1.0, 0.6), "cocitation": (1.0, 0.0), "coupling": (0.0, 1.0), "both_equal": (1.0, 1.0)}


def main() -> None:
    s = Settings()
    rows = list(csv.DictReader(open(HERE / "manifest.csv")))
    out = []
    for row in rows:
        aid = row["arxiv_id"]
        paper = R.parse_works(get(R.resolve_requests([f"10.48550/arxiv.{aid}"], [], s)[0]))
        if not paper or len(paper[0].references) < 10:
            print(aid, "not in OpenAlex or too few references")
            continue
        me = paper[0]
        mine: dict[str, R.Work] = {}
        for req in R.resolve_requests([], me.references, s):
            for w in R.parse_works(get(req)):
                mine[w.id] = w
        seeds = sorted((w for w in mine.values() if w.cited_by < R.GENERIC_CITES), key=lambda w: w.cited_by)
        citing = R.parse_works(get(R.citing_request([w.id for w in seeds[: R.MAX_CITING_SEEDS]], s))) if len(seeds) >= 3 else []
        citing = [w for w in citing if w.id != me.id]
        rec = {"arxiv_id": aid, "venue": row["venue"], "refs": len(mine)}
        for name, weights in VARIANTS.items():
            hits5 = hits10 = 0
            for held in mine:
                rest = [w for k, w in mine.items() if k != held]
                ranked = [c.work.id for c in R.score(rest, citing, [], top=10, weights=weights)]
                hits5 += held in ranked[:5]
                hits10 += held in ranked[:10]
            rec[name] = [hits5, hits10]
        out.append(rec)
        print(rec, flush=True)
    (HERE / "related.json").write_text(json.dumps(out, indent=1))
    total = sum(r["refs"] for r in out)
    t5 = sum(r["both"][0] for r in out)
    any5 = sum(1 for r in out if r["both"][0])
    rows_md = []
    for name in VARIANTS:
        a = sum(r[name][0] for r in out)
        b = sum(r[name][1] for r in out)
        rows_md.append(f"| {LABELS[name]} | {a} ({a / total:.1%}) | {b} ({b / total:.1%}) |")
    lines = [
        "# Missing related work: leave-one-out on the eval corpus",
        "",
        f"{len(out)} papers, {total} references found in OpenAlex. Each reference was hidden in turn; the table counts how",
        "often the suggestions made from the other references bring it back.",
        "",
        "| ranking | recovered in the top 5 | recovered in the top 10 |",
        "|---|---|---|",
        *rows_md,
        "",
        f"Papers where at least one hidden reference came back in the top 5: {any5} of {len(out)}.",
        "",
        f"Put differently: for a paper with 50 references, about {round(50 * t5 / total)} of them would have been suggested in",
        "the top 5 had the authors forgotten them. This is a lower bound: a good suggestion the authors did not cite",
        "counts as a miss here. Coupling alone is weak, but it adds recent papers that co-citation cannot see yet.",
    ]
    (HERE / "related.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
