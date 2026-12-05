"""Output formats: human text, JSON, and GitHub Actions annotations."""

from __future__ import annotations

import json
import os
import sys
from collections import Counter

from .model import Finding, Severity

_COLORS = {Severity.ERROR: "\033[31m", Severity.WARNING: "\033[33m", Severity.INFO: "\033[36m"}
_RESET, _DIM, _BOLD = "\033[0m", "\033[2m", "\033[1m"


def _use_color(stream) -> bool:
    return hasattr(stream, "isatty") and stream.isatty() and "NO_COLOR" not in os.environ


def summary_line(findings: list[Finding]) -> str:
    c = Counter(f.severity for f in findings)
    parts = [f"{c[Severity.ERROR]} error(s)", f"{c[Severity.WARNING]} warning(s)"]
    if c[Severity.INFO]:
        parts.append(f"{c[Severity.INFO]} note(s)")
    return ", ".join(parts)


def format_text(results: dict[str, list[Finding]], stream=sys.stdout, readiness: dict[str, dict] | None = None) -> str:
    color = _use_color(stream)

    def paint(s: str, code: str) -> str:
        return f"{code}{s}{_RESET}" if color else s

    lines: list[str] = []
    for file, findings in results.items():
        lines.append(paint(file, _BOLD))
        if not findings:
            lines.append("  no problems found")
        for f in findings:
            sev = paint(f"{f.severity.value:<7}", _COLORS[f.severity])
            lines.append(f"  {sev} {f.rule_id}  {f.location!s:<18} {f.message}")
            if f.snippet:
                lines.append(paint(f"{'':38}“{f.snippet}”", _DIM))
            if f.hint:
                lines.append(paint(f"{'':38}hint: {f.hint}", _DIM))
        if readiness and file in readiness:
            lines.append(paint("  " + readiness_line(readiness[file]), _BOLD))
        lines.append("")
    all_findings = [f for fs in results.values() for f in fs]
    lines.append(summary_line(all_findings) + f" in {len(results)} file(s)")
    return "\n".join(lines)


def readiness_line(rd: dict) -> str:
    """'readiness 73/100, Almost ready. Biggest: ANON002 (-6), NOT004 (-3)'."""
    out = f"readiness {rd['score']}/100, {rd['label']}"
    if rd["deductions"]:
        out += ". Biggest: " + ", ".join(f"{d['rule']} (-{d['points']})" for d in rd["deductions"][:3])
    return out


def format_json(results: dict[str, list[Finding]], readiness: dict[str, dict] | None = None) -> str:
    data: dict = {"files": {file: [f.to_dict() for f in fs] for file, fs in results.items()}}
    if readiness is not None:
        data["readiness"] = readiness
    return json.dumps(
        data,
        indent=2,
        ensure_ascii=False,
    )


def _gh_escape(s: str, prop: bool = False) -> str:
    s = s.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    if prop:
        s = s.replace(":", "%3A").replace(",", "%2C")
    return s


def format_github(results: dict[str, list[Finding]], readiness: dict[str, dict] | None = None) -> str:
    level = {Severity.ERROR: "error", Severity.WARNING: "warning", Severity.INFO: "notice"}
    out = []
    for findings in results.values():
        for f in findings:
            props = [f"file={_gh_escape(f.location.file, True)}", f"title={_gh_escape(f.rule_id, True)}"]
            if f.location.line:
                props.append(f"line={f.location.line}")
            msg = f"{f.location}: {f.message}"
            if f.snippet:
                msg += f"\n“{f.snippet}”"
            if f.hint:
                msg += f"\nhint: {f.hint}"
            out.append(f"::{level[f.severity]} {','.join(props)}::{_gh_escape(msg)}")
    for file, rd in (readiness or {}).items():
        out.append(f"blindlint: {file}: {readiness_line(rd)}")
    all_findings = [f for fs in results.values() for f in fs]
    out.append(f"blindlint: {summary_line(all_findings)} in {len(results)} file(s)")
    return "\n".join(out)
