"""Plain functions behind the web UIs: the local server (`blindlint ui`) and the in-browser Pyodide demo.

Nothing here imports server modules, so it runs unchanged inside Pyodide. The network is only used when the
caller asks for online reference checks: the local server then looks references up from Python, and the browser
demo drives `CitationSession` from JavaScript, which does the fetching.
"""

from __future__ import annotations

import base64
import json
import sys
import tempfile
from pathlib import Path

from .citations.pipeline import Progress, pipeline
from .citations.refs import references_for
from .citations.sources import Request, Response, settings_from
from .engine import check_document, skipped_modules
from .loaders import load
from .loaders import unpack_zip as _unpack_zip
from .numbers.results import NumbersSettings, ResultSpec
from .registry import Context
from .score import coverage, readiness
from .text_report import render_markdown
from .venues import VENUES, custom_venue, get_venue


def venues() -> list[dict]:
    return [v.to_dict() for v in VENUES.values()]


def run_check(data: bytes, filename: str, options: dict) -> dict:
    suffix = Path(filename).suffix.lower()
    if suffix not in (".pdf", ".tex", ".zip", ".bib"):
        raise ValueError("Drop a .pdf file, a single .tex or .bib file, or a .zip of your LaTeX project.")
    venue = None
    if options.get("max_pages"):
        venue = custom_venue(int(options["max_pages"]))
    elif options.get("venue"):
        venue = get_venue(options["venue"])
    ctx = Context(
        venue=venue,
        identity=[s.strip() for s in options.get("identity", []) if s.strip()],
        allow_urls=[s.strip() for s in options.get("allow_urls", []) if s.strip()],
    )
    # In the browser, Python cannot open sockets; the page runs CitationSession instead.
    if options.get("online") and sys.platform != "emscripten":
        ctx.online = True
        ctx.citations = settings_from()
    notation = None
    with tempfile.TemporaryDirectory(prefix="blindlint-") as tmp:
        if suffix == ".zip":
            path = _unpack_zip(data, Path(tmp))
        else:
            path = Path(tmp) / f"upload{suffix}"
            path.write_bytes(data)
        ctx.numbers = NumbersSettings(results=_write_results(Path(tmp) / "results", options.get("results") or []))
        findings = check_document(path, ctx, set(options.get("ignore", [])))
        if suffix not in (".pdf", ".bib"):
            from .notation.table import notation_rows, render_table

            rows = notation_rows(load(path))
            notation = {"rows": rows[:500], "latex": render_table(rows, "latex"), "markdown": render_table(rows, "markdown")}
    out = _finding_dicts(findings, filename, f"upload{suffix}:")
    if notation:
        for r in notation["rows"]:
            r["defined_at"] = r["defined_at"].replace(f"upload{suffix}:", f"{filename}:")
    skipped = sorted(skipped_modules(ctx))
    result = {
        "file": filename,
        "venue": venue.label if venue else None,
        "venue_info": venue.to_dict() if venue else None,
        "skipped": skipped,
        "findings": out,
        "readiness": readiness(findings).to_dict(),
        "coverage": coverage("pdf" if suffix == ".pdf" else "tex", venue, bool(ctx.identity), options.get("ignore", []), skipped),
        "notation": notation,
    }
    result["report_markdown"] = render_markdown([result])
    result["report_ai"] = render_markdown([result], for_ai=True)
    return result


def _finding_dicts(findings, filename: str, temp_prefix: str = "") -> list[dict]:
    out = []
    for f in findings:
        d = f.to_dict()
        d["file"] = filename
        d["location"] = str(f.location)
        if temp_prefix:
            d["location"] = d["location"].replace(temp_prefix, f"{filename}:")
            d["message"] = d["message"].replace(temp_prefix, f"{filename}:")
        out.append(d)
    return out


def _write_results(folder: Path, results: list) -> list[ResultSpec]:
    """Result files sent along with the paper: [{"name": "main.json", "b64": "..."}]. Matched to \\pfresults by name."""
    specs = []
    folder.mkdir(exist_ok=True)
    for i, r in enumerate(results):
        name = Path(str(r.get("name") or f"results{i}.json")).name
        target = folder / str(i)
        target.mkdir()
        f = target / name
        try:
            f.write_bytes(base64.b64decode(r.get("b64") or ""))
        except ValueError as e:
            raise ValueError(f"{name}: could not read the uploaded file") from e
        specs.append(ResultSpec(f, name=name, origin="uploaded results"))
    return specs


def check_file_json(path: str, filename: str, options_json: str) -> str:
    """Entry point for the browser demo: the page writes the dropped file to `path` in Pyodide's memory filesystem."""
    p = Path(path)
    try:
        return json.dumps(run_check(p.read_bytes(), filename, json.loads(options_json)), ensure_ascii=False)
    finally:
        p.unlink(missing_ok=True)


class CitationSession:
    """Online reference checks for the browser demo, one HTTP request at a time.

    JavaScript calls `next()` for the next request ({"url", "source", "interval", ...}) or the final findings
    ({"done": true, "findings": [...]}), fetches the URL itself, and hands the answer back with `feed()`.
    """

    def __init__(self, path: str, filename: str, ignore: list[str] | None = None):
        suffix = Path(filename).suffix.lower()
        with tempfile.TemporaryDirectory(prefix="blindlint-") as tmp:
            if suffix == ".zip":
                p = _unpack_zip(Path(path).read_bytes(), Path(tmp))
            else:
                p = Path(tmp) / f"upload{suffix}"
                p.write_bytes(Path(path).read_bytes())
            refs = references_for(load(p))
        self.filename = filename
        self.settings = settings_from(browser=True)
        ignore = set(ignore or [])
        self.settings.retractions = not {"CITE006", "CITE007"} <= ignore
        self.settings.related = "CITE008" not in ignore
        self.progress = Progress()
        self.gen = pipeline(refs, self.settings, self.progress)
        self.report = None
        self.pending: Request | None = None
        self._advance(None)

    def _advance(self, resp: Response | None) -> None:
        try:
            self.pending = self.gen.send(resp)
        except StopIteration as stop:
            self.report, self.pending = stop.value, None

    def next(self) -> str:
        if self.pending is None:
            from .rules.citations import findings_from_report

            findings = findings_from_report(self.report, self.filename)
            return json.dumps({"done": True, "findings": _finding_dicts(findings, self.filename)}, ensure_ascii=False)
        req, p = self.pending, self.progress
        return json.dumps(
            {
                "url": req.url,
                "source": req.source,
                "interval": req.interval,
                "headers": req.headers,
                "step": p.step,
                "progress": [p.i, p.n],
                "label": p.label,
            }
        )

    def feed(self, status: int, body: str) -> None:
        if self.pending is None:
            return
        head = (body or "").lstrip()[:200].lower()
        if status == 200 and (head.startswith("<!doctype html") or head.startswith("<html")):
            status, body = 0, ""
        self._advance(Response(int(status), body or ""))


def citation_session(path: str, filename: str) -> CitationSession:
    return CitationSession(path, filename)


def add_citation_findings(data: dict, extra: list[dict]) -> dict:
    """Fold the browser's citation findings into a run_check result: findings, score, coverage and reports."""
    from .model import Finding, Location, Severity

    rank = {"error": 0, "warning": 1, "info": 2}
    data = dict(data)
    data["findings"] = sorted(data["findings"] + extra, key=lambda d: rank.get(d["severity"], 3))
    objs = [
        Finding(
            d["rule"],
            Severity(d["severity"]),
            d["message"],
            Location(d["file"], d.get("page"), d.get("line"), d.get("where")),
            d.get("snippet"),
            d.get("hint"),
        )
        for d in data["findings"]
    ]
    data["readiness"] = readiness(objs).to_dict()
    data["skipped"] = [m for m in data.get("skipped", []) if m != "citations"]
    data["coverage"] = [dict(c, status="checked", note="") if c["module"] == "citations" else c for c in data.get("coverage", [])]
    data["report_markdown"] = render_markdown([data])
    data["report_ai"] = render_markdown([data], for_ai=True)
    return data


def add_citation_findings_json(data_json: str, extra_json: str) -> str:
    return json.dumps(add_citation_findings(json.loads(data_json), json.loads(extra_json)), ensure_ascii=False)
