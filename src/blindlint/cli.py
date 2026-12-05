"""Command-line interface: `blindlint check`, `blindlint notation`, `blindlint rules`, `blindlint venues`."""

from __future__ import annotations

import argparse
import sys
from dataclasses import replace
from pathlib import Path

from . import __version__
from .config import ConfigError, find_config, load_config
from .engine import check_document, skipped_modules
from .loaders import LoadError
from .model import Finding, Severity
from .numbers.results import ResultSpec, describe, load_registry
from .registry import Context, all_rules
from .report import format_github, format_json, format_text
from .score import report_entry
from .sources import materialize
from .venues import FIELDS, VENUES, Venue, VenueFileError, custom_venue, get_venue, load_venue_file, search_venues


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="blindlint",
        description="Lint a paper before you submit it: anonymity leaks, page limits, required sections.",
    )
    p.add_argument("--version", action="version", version=f"blindlint {__version__}")
    sub = p.add_subparsers(dest="command")

    c = sub.add_parser("check", help="check PDFs, .tex files, LaTeX project folders, .zip files, Git or Overleaf links")
    c.add_argument(
        "paths",
        nargs="*",
        default=["."],
        help="paper.pdf, main.tex, refs.bib, a LaTeX project folder or .zip, a Git repository URL, or an Overleaf project link "
        "(default: the current folder)",
    )
    c.add_argument("--venue", help=f"venue rules to apply, e.g. iclr, acl, cvpr ({len(VENUES)} built in; see `blindlint venues`)")
    c.add_argument("--max-pages", type=int, help="page limit for a venue not in the list")
    c.add_argument(
        "--identity",
        action="append",
        default=[],
        metavar="TERM",
        help="a name, affiliation or handle that must not appear (repeatable)",
    )
    c.add_argument(
        "--allow-url", action="append", default=[], metavar="SUBSTRING", help="URLs containing this text are fine (repeatable)"
    )
    c.add_argument(
        "--results",
        action="append",
        default=[],
        metavar="PATH",
        help="result file or folder (JSON, JSONL, CSV, TensorBoard events) to check \\pfnum values against (repeatable)",
    )
    c.add_argument("--ignore", action="append", default=[], metavar="RULE", help="skip a rule, e.g. ANON002 (repeatable)")
    c.add_argument("--config", type=Path, help="path to blindlint.toml (default: search from the current directory up)")
    c.add_argument(
        "--format",
        choices=["text", "json", "github", "markdown"],
        default="text",
        help="markdown prints the full report with the readiness score",
    )
    c.add_argument(
        "--fail-on",
        choices=["error", "warning", "never"],
        default="error",
        help="exit with status 1 when findings at this level or above exist (default: error)",
    )
    c.add_argument("--show-info", action="store_true", help="also show notes such as the page count")
    c.add_argument(
        "--online",
        action="store_true",
        help="look every reference up in Crossref, DBLP, Semantic Scholar, OpenAlex and arXiv to catch ghost citations "
        "(sends reference titles, never the paper)",
    )
    c.add_argument("--no-cache", action="store_true", help="with --online: do not read or write the lookup cache")
    c.add_argument(
        "--report",
        type=Path,
        metavar="PATH",
        help="also write the full report as Markdown (score, what lowered it, every finding) to this file",
    )
    c.add_argument(
        "--for-ai",
        action="store_true",
        help="with --format markdown or --report: start the report with a request, ready to paste into an AI chat",
    )
    c.add_argument("--no-score", action="store_true", help="do not print the readiness score")

    u = sub.add_parser("ui", help="open a local web page: drop a PDF, pick a venue, see the findings")
    u.add_argument("--port", type=int, default=8765)
    u.add_argument("--no-browser", action="store_true", help="do not open a browser window")

    nt = sub.add_parser("notation", help="print the paper's notation table: every symbol, its meaning, where it is defined")
    nt.add_argument(
        "path", help="main.tex, a LaTeX project folder or .zip, or a Git/Overleaf link (a PDF works too, with less detail)"
    )
    nt.add_argument("--format", choices=["markdown", "latex", "csv", "json"], default="markdown")
    nt.add_argument("--all", action="store_true", help="also list symbols that are used but never defined")
    nt.add_argument(
        "--sort", choices=["alpha", "appearance"], default="alpha", help="group by alphabet (default) or keep reading order"
    )
    nt.add_argument("-o", "--output", type=Path, help="write to this file instead of the terminal")

    n = sub.add_parser("numbers", help="helpers for numbers with provenance (\\pfnum)")
    nsub = n.add_subparsers(dest="numbers_command")
    k = nsub.add_parser("keys", help="list the keys and values blindlint reads from result files")
    k.add_argument("paths", nargs="+", help="result files or folders")
    k.add_argument("--grep", help="only keys containing this text")
    nsub.add_parser("latex", help="print the two LaTeX lines that define \\pfnum and \\pfresults")

    sub.add_parser("rules", help="list all rules")
    v = sub.add_parser("venues", help="list or search built-in venues and where their numbers come from")
    v.add_argument("query", nargs="?", help="search by name, alias, full name or field, e.g. `neurips`, `robotics`")
    v.add_argument("--search", "-s", dest="search", metavar="TEXT", help="same as the positional search text")
    v.add_argument("--field", choices=sorted(FIELDS), help="only venues in this field")
    v.add_argument("--json", action="store_true", help="print the matching venues as JSON")
    v.add_argument("--markdown", action="store_true", help="print a Markdown table of the venues (used for docs/VENUES.md)")
    v.add_argument(
        "--validate",
        nargs="*",
        metavar="FILE",
        help="check venue TOML files against the schema (default: all built-in files) and exit",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "ui":
        from .ui import serve

        serve(port=args.port, open_browser=not args.no_browser)
        return 0
    if args.command == "notation":
        return run_notation(args)
    if args.command == "rules":
        for r in all_rules():
            print(f"{r.id}  {r.severity.value:<7} {r.module:<10} {r.name}\n        {r.description}")
        return 0
    if args.command == "numbers":
        return run_numbers(args, parser)
    if args.command == "venues":
        return run_venues(args)
    if args.command != "check":
        parser.print_help()
        return 2
    return run_check(args)


def run_venues(args: argparse.Namespace) -> int:
    if args.validate is not None:
        from .venues import DATA_DIR, load_venues

        try:
            if args.validate:
                for f in args.validate:
                    load_venue_file(Path(f))
                n = len(args.validate)
            else:
                n = len(load_venues(DATA_DIR))
        except VenueFileError as e:
            print(f"blindlint: {e}", file=sys.stderr)
            return 1
        print(f"{n} venue file{'s' if n != 1 else ''} OK")
        return 0

    query = args.search or args.query or ""
    found = search_venues(query, field=args.field)
    if args.json:
        import json

        print(json.dumps([v.to_dict() for v in found], indent=2, ensure_ascii=False))
        return 0
    if args.markdown:
        print(venues_markdown(found))
        return 0
    if not found:
        print(f"no venue matches {query!r}; use --max-pages N for a venue that is not built in", file=sys.stderr)
        return 1
    for v in found:
        print(_venue_block(v))
    if not query and not args.field:
        print(f"{len(found)} venues. Search with `blindlint venues WORD`, e.g. `blindlint venues robotics`.")
    return 0


def venues_markdown(venues: list[Venue]) -> str:
    out = [
        "# Venues",
        "",
        "Generated by `blindlint venues --markdown > docs/VENUES.md`; do not edit by hand. Each venue is one file in",
        "[`src/blindlint/venues/data/`](../src/blindlint/venues/data/). To add or fix one, see",
        "[CONTRIBUTING.md](../CONTRIBUTING.md#adding-or-fixing-a-venue).",
        "",
        f"{len(venues)} venues, {sum(v.verified for v in venues)} checked against the official call. "
        "Unverified ones come from earlier calls and need someone to check them.",
    ]
    by_field: dict[str, list[Venue]] = {}
    for v in venues:
        by_field.setdefault(v.fields[0], []).append(v)
    for field in FIELDS:
        if field not in by_field:
            continue
        out += [
            "",
            f"## {FIELDS[field]}",
            "",
            "| Key | Venue | Limit | Review | Checked | Also accepts |",
            "|---|---|---|---|---|---|",
        ]
        for v in sorted(by_field[field], key=lambda v: v.name.lower()):
            limit = v.label[len(v.name) + 2 : -1]
            checked = f"[{v.checked}]({v.source})" if v.verified else f"[unverified]({v.source})"
            if v.archive:
                checked += f" ([archived copy]({v.archive}))"
            aliases = ", ".join(f"`{a}`" for a in v.aliases)
            out.append(f"| `{v.key}` | {v.full_name} | {limit} | {v.review} | {checked} | {aliases} |")
    return "\n".join(out)


def _venue_block(v: Venue) -> str:
    status = f"checked {v.checked}" if v.verified else "UNVERIFIED, check the official call"
    if v.archive:
        status += " from an archived copy"
    aliases = f"  also: {', '.join(v.aliases)}" if v.aliases else ""
    lines = [
        f"{v.key:<16} {v.label}  [{v.review}; {status}]{aliases}",
        f"{'':<16} {v.full_name}",
    ]
    if v.notes:
        lines.append(f"{'':<16} {v.notes}")
    lines.append(f"{'':<16} {v.source}")
    return "\n".join(lines)


def run_check(args: argparse.Namespace) -> int:
    try:
        cfg_path = args.config or find_config(Path.cwd())
        ctx, ignore = _check_context(args, load_config(cfg_path))
    except (ConfigError, KeyError) as e:
        print(f"blindlint: {e.args[0] if isinstance(e, KeyError) else e}", file=sys.stderr)
        return 2
    venue = ctx.venue

    results = {}
    entries = {}
    load_failed = False
    for path in args.paths:
        try:
            with materialize(path) as local:
                run_ctx, run_ignore = ctx, ignore
                if cfg_path is None and local != Path(path):
                    # A cloned repository or unpacked .zip may carry its own blindlint.toml.
                    own = _own_config(local)
                    if own is not None:
                        run_ctx, run_ignore = _check_context(args, load_config(own))
                findings = [_relabel(f, local, path) for f in check_document(local, run_ctx, run_ignore)]
                kind = "pdf" if local.suffix.lower() == ".pdf" else "tex"
        except (LoadError, ConfigError) as e:
            print(f"blindlint: {e}", file=sys.stderr)
            load_failed = True
            continue
        except KeyError as e:
            print(f"blindlint: {path}: {e.args[0]}", file=sys.stderr)
            load_failed = True
            continue
        results[path] = findings
        if run_ctx.progress:
            print("\r\033[K", end="", file=sys.stderr, flush=True)
        entries[path] = report_entry(path, findings, run_ctx, kind, run_ignore, skipped_modules(run_ctx))
    scores = None if args.no_score else {p: e["readiness"] for p, e in entries.items()}

    # related-work suggestions are notes, but the user asked for them by going online
    shown = {
        k: [f for f in v if args.show_info or f.severity is not Severity.INFO or f.rule_id in ALWAYS_SHOWN]
        for k, v in results.items()
    }
    if args.format == "markdown":
        from .text_report import render_markdown

        print(render_markdown(list(entries.values()), for_ai=args.for_ai), end="")
    elif args.format == "json":
        print(format_json(shown, scores))
    elif args.format == "github":
        print(format_github(shown, scores))
    else:
        print(format_text(shown, readiness=scores))
        if venue is not None and args.format == "text":
            if not venue.verified:
                print(f"note: the {venue.name} rules here are unverified; check them against {venue.source}")
            if venue.review == "single-blind":
                print(f"note: {venue.name} is single-blind, so anonymity checks were skipped.")
        if venue is None and args.format == "text":
            print("tip: pass --venue to check page limits and required sections; `blindlint venues` lists them.")
        if not ctx.identity and args.format == "text" and not (venue and venue.review == "single-blind"):
            print("tip: add your names and affiliations with --identity or in blindlint.toml to catch them anywhere.")
        if not ctx.online and args.format == "text":
            print("tip: add --online to check that every reference exists (catches invented citations).")

    if args.report and entries:
        from .text_report import render_markdown

        args.report.write_text(render_markdown(list(entries.values()), for_ai=args.for_ai), encoding="utf-8")
        print(f"blindlint: wrote the report to {args.report}", file=sys.stderr)

    if load_failed:
        return 2
    if args.fail_on == "never":
        return 0
    threshold = Severity.ERROR.rank if args.fail_on == "error" else Severity.WARNING.rank
    worst = max((f.severity.rank for fs in results.values() for f in fs), default=-1)
    return 1 if worst >= threshold else 0


def _check_context(args: argparse.Namespace, cfg) -> tuple[Context, set[str]]:
    """Command-line options win over blindlint.toml. Raises KeyError for an unknown venue."""
    venue = None
    if args.max_pages:
        venue = custom_venue(args.max_pages)
    elif args.venue or cfg.venue:
        venue = get_venue(args.venue or cfg.venue)
    elif cfg.max_pages:
        venue = custom_venue(cfg.max_pages)
    numbers = cfg.numbers
    if args.results:
        numbers = replace(numbers, results=numbers.results + [ResultSpec(Path(p), origin="--results") for p in args.results])
    from .citations.sources import settings_from

    online = args.online or cfg.online
    ignore = set(cfg.ignore) | set(args.ignore)
    citations = None
    if online:
        citations = settings_from(cfg.contact, cfg.citation_sources)
        citations.retractions = not {"CITE006", "CITE007"} <= ignore
        citations.related = "CITE008" not in ignore
    ctx = Context(
        venue=venue,
        identity=cfg.identity + args.identity,
        allow_urls=cfg.allow_urls + args.allow_url,
        numbers=numbers,
        online=online,
        citations=citations,
        ignore_refs=cfg.ignore_refs,
        no_cache=args.no_cache,
        progress=_progress if online and sys.stderr.isatty() else None,
    )
    return ctx, ignore


def _own_config(local: Path) -> Path | None:
    """blindlint.toml in a fetched folder, or in a parent folder up to the top of the temporary copy."""
    start = local if local.is_dir() else local.parent
    for d in [start, *start.parents]:
        for name in ("blindlint.toml", ".blindlint.toml"):
            if (d / name).is_file():
                return d / name
        if d.name in ("repo", "project") and d.parent.name.startswith("blindlint-"):
            break
    return None


def _relabel(f: Finding, local: Path, spec: str) -> Finding:
    """Findings on a downloaded PDF name the temporary file; show what the user typed instead."""
    if str(local) != spec and f.location.file == str(local):
        return replace(f, location=replace(f.location, file=spec))
    return f


def run_notation(args: argparse.Namespace) -> int:
    from .loaders import load
    from .notation.table import notation_rows, pdf_rows, render_table

    try:
        with materialize(args.path) as local:
            doc = load(local)
    except LoadError as e:
        print(f"blindlint: {e}", file=sys.stderr)
        return 2
    rows = notation_rows(doc, include_undefined=args.all, sort=args.sort) if doc.kind == "tex" else pdf_rows(doc)
    out = render_table(rows, args.format)
    if args.output:
        args.output.write_text(out, encoding="utf-8")
        print(f"wrote {len(rows)} symbols to {args.output}", file=sys.stderr)
    else:
        print(out, end="")
    if not rows:
        print("blindlint: no symbol definitions found", file=sys.stderr)
    return 0


def run_numbers(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    if args.numbers_command == "latex":
        from .numbers.latex import LATEX_SNIPPET

        print(LATEX_SNIPPET)
        return 0
    if args.numbers_command != "keys":
        parser.parse_args(["numbers", "--help"])
        return 2
    reg = load_registry([ResultSpec(Path(p)) for p in args.paths])
    for p in reg.problems:
        print(f"blindlint: {p.message}", file=sys.stderr)
    rows = [r for r in describe(reg) if not args.grep or args.grep.lower() in r[0].lower()]
    width = max((len(k) for k, _, _ in rows), default=0)
    for key, value, _file in rows:
        print(f"{key:<{width}}  {value}")
    if not rows and not reg.problems:
        print("no numeric values found", file=sys.stderr)
    return 2 if reg.problems else 0


ALWAYS_SHOWN = {"CITE008"}


def _progress(p) -> None:
    if p.step == "lookup":
        label = p.label if len(p.label) < 30 else p.label[:29] + "…"
        msg = f"looking up references {p.i}/{p.n}  {label}"
    else:
        msg = p.label
    print(f"\r{msg}\033[K", end="", file=sys.stderr, flush=True)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
