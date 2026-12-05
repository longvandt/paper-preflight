"""Retracted references, from Crossref's metadata (which includes the Retraction Watch database since 2023).

Crossref lists every notice that updates a work under `updated-by`: retractions, withdrawals, removals,
expressions of concern and corrections, each with the notice's DOI and date. Publishers deposit their own notices,
and Retraction Watch adds the ones it tracks (source "retraction-watch"). One request checks up to 40 DOIs.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from urllib.parse import urlencode

from .sources import Request, Response, Settings

BATCH = 40
RETRACTED = {"retraction", "withdrawal", "removal"}
CONCERN = {"expression_of_concern"}


@dataclass
class Notice:
    doi: str  # the cited work's DOI
    kind: str  # "retraction", "withdrawal", "removal", "expression_of_concern"
    notice_doi: str | None
    year: int | None
    source: str  # "publisher" or "retraction-watch"
    title: str = ""

    @property
    def retracted(self) -> bool:
        return self.kind in RETRACTED

    @property
    def label(self) -> str:
        return {"expression_of_concern": "an expression of concern"}.get(self.kind, f"a {self.kind}")


def requests(dois: list[str], s: Settings) -> list[Request]:
    interval = 0.25 if s.contact else 1.0
    out = []
    uniq = list(dict.fromkeys(d.lower() for d in dois if d))
    for i in range(0, len(uniq), BATCH):
        chunk = uniq[i : i + BATCH]
        params = {"filter": ",".join(f"doi:{d}" for d in chunk), "select": "DOI,title,updated-by", "rows": len(chunk)}
        if s.contact:
            params["mailto"] = s.contact
        out.append(Request("Crossref", "https://api.crossref.org/works?" + urlencode(params), interval))
    return out


def parse(resp: Response) -> list[Notice]:
    try:
        data = json.loads(resp.body)
    except (ValueError, TypeError):
        return []
    items = ((data or {}).get("message") or {}).get("items") or []
    out: list[Notice] = []
    for it in items:
        doi = (it.get("DOI") or "").lower()
        title = (it.get("title") or [""])[0]
        best: Notice | None = None
        for u in it.get("updated-by") or []:
            kind = (u.get("type") or "").lower().replace("-", "_")
            if kind not in RETRACTED | CONCERN:
                continue
            parts = (u.get("updated") or {}).get("date-parts") or [[None]]
            year = parts[0][0] if parts and parts[0] else None
            n = Notice(doi, kind, (u.get("DOI") or "").lower() or None, year, u.get("source") or "publisher", title)
            if best is None or (n.retracted and not best.retracted):
                best = n
        if best:
            out.append(best)
    return out
