"""The full report as Markdown: score, what lowered it, what was checked, and every finding.

Markdown because it reads fine as plain text, renders on GitHub and in notes apps, and is what chat
assistants take best. The web UI shows the same report on the page and copies it with one click;
`for_ai=True` puts a short request in front so the text can be pasted straight into an AI chat.
Used by `blindlint check --format markdown` and by `api.run_check`; both pass dicts from
`score.report_entry` (or `api.run_check`).
"""

from __future__ import annotations

from . import __version__
from .model import Severity
from .score import ALMOST, POINTS, READY

_SEV_WORD = {"error": "Error", "warning": "Warning", "info": "Note"}
_STATUS_WORD = {"checked": "checked", "partial": "partly checked", "not-checked": "not checked"}

AI_PROMPT = """I am about to submit the paper below to a conference. A pre-submission checker (blindlint) \
found the problems listed in this report. Please help me fix them:

1. Go through the problems in the order of "What lowers the score" (biggest first).
2. For each one, explain in one or two sentences why it matters for submission, then give the exact fix \
(the LaTeX change, the sentence to rewrite, or the setting to change).
3. If a finding looks like a false alarm, say so and explain why.
4. Do not invent problems the report does not list, and do not rewrite parts of the paper that are fine.

If you need a section of the paper to suggest a fix, ask me for it.
"""


def _cell(text: str) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def _quote(text: str) -> str:
    return " ".join(str(text).split())


def file_markdown(entry: dict, level: int = 2) -> str:
    h = "#" * level
    rd = entry["readiness"]
    out = [f"{h} {entry['file']}", ""]
    out.append(f"- Venue: {entry['venue']}" if entry.get("venue") else "- Venue: none picked (page limits not checked)")
    vi = entry.get("venue_info")
    if vi and not vi.get("verified", True):
        out.append(f"- The {vi['name']} rules used here are unverified; check them against {vi['source']}")
    out.append(f"- Readiness: **{rd['score']}/100, {rd['label']}**. {rd['summary']}")
    notes = sum(1 for f in entry["findings"] if f["severity"] == "info")
    out.append(f"- Found: {rd['errors']} error(s), {rd['warnings']} warning(s), {notes} note(s)")
    out.append("")

    out += [f"{h}# What lowers the score", ""]
    if rd["deductions"]:
        out += ["| Points | Level | Rule | Problem | Found |", "|---:|---|---|---|---:|"]
        for d in rd["deductions"]:
            out.append(
                f"| -{d['points']} | {_SEV_WORD[d['severity']]} | {d['rule']} | {_cell(d['title'])} ({_cell(d['module_label'])}) | {d['count']} |"
            )
    else:
        out.append("Nothing. Every check that ran came back clean.")
    out.append("")

    if entry.get("coverage"):
        out += [f"{h}# What was checked", ""]
        for c in entry["coverage"]:
            line = f"- {c['label']}: {_STATUS_WORD[c['status']]}"
            out.append(line + (f". {c['note']}" if c["note"] else ""))
        out.append("")

    if entry["findings"]:
        out += [f"{h}# Findings", ""]
        for i, f in enumerate(entry["findings"], start=1):
            where = f" ({f['location']})" if f.get("location") else ""
            out.append(f"{i}. **{_SEV_WORD[f['severity']]} {f['rule']}**{where}: {_quote(f['message'])}")
            if f.get("snippet"):
                out.append(f"   - Text: “{_quote(f['snippet'])}”")
            if f.get("hint"):
                out.append(f"   - Fix: {_quote(f['hint'])}")
        out.append("")
    return "\n".join(out)


def render_markdown(entries: list[dict], for_ai: bool = False) -> str:
    e1, e2, e3 = POINTS[Severity.ERROR]
    w1, w2, w3 = POINTS[Severity.WARNING]
    out = []
    if for_ai:
        out += [AI_PROMPT, "---", ""]
    out += [f"# Submission readiness report (blindlint {__version__})", ""]
    out += [file_markdown(e) for e in entries]
    out.append(
        f"How the score works: every paper starts at 100. Each rule that finds a problem takes points off: an error "
        f"{e1} (+{e2} per repeat, at most {e3}), a warning {w1} (+{w2} per repeat, at most {w3}), notes nothing. "
        f"Any error means Not ready. With no errors, {READY}+ is Ready to submit and {ALMOST}+ is Almost ready. "
        "The score only covers what was checked."
    )
    return "\n".join(out).rstrip() + "\n"
