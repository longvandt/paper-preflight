"""The readiness score: one number from 0 to 100 that sums up a check, with every lost point explained.

The score starts at 100. Each rule that fired takes points away, by severity:

    error    12 points, plus 4 for each further finding of the same rule, at most 24 per rule
    warning   3 points, plus 1 for each further finding of the same rule, at most 6 per rule
    note      nothing

Repeats cost less than the first finding because ten leaked e-mail addresses are one problem to fix, not ten.
The cap per rule keeps one noisy rule from hiding everything else. The verdict follows from the findings:
any error means "Not ready", because errors are the problems that can get a paper desk-rejected
(a name on the first page, too many pages); otherwise 90 and up is "Ready to submit", 75 and up "Almost ready".

The score only covers what was checked. `coverage()` lists what was not, such as page limits when no
venue was given, so a high score on a half-checked paper does not look like a clean bill of health.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field

from .model import Finding, Severity

# (first finding, each further finding, cap per rule)
POINTS = {Severity.ERROR: (12, 4, 24), Severity.WARNING: (3, 1, 6), Severity.INFO: (0, 0, 0)}
READY, ALMOST = 90, 75

MODULE_LABELS = {
    "anonymity": "Anonymity",
    "pages": "Page and word limits, required sections",
    "numbers": "Numbers match your results",
    "notation": "Math notation",
    "citations": "Citations",
    "self-citation": "Self-citation",
}


def module_label(module: str) -> str:
    return MODULE_LABELS.get(module, module.replace("-", " ").replace("_", " ").capitalize())


@dataclass
class Deduction:
    rule: str
    title: str  # what the rule looks for, in plain words
    module: str
    severity: str
    count: int
    points: int

    def to_dict(self) -> dict:
        return {
            "rule": self.rule,
            "title": self.title,
            "module": self.module,
            "module_label": module_label(self.module),
            "severity": self.severity,
            "count": self.count,
            "points": self.points,
        }


@dataclass
class Readiness:
    score: int
    verdict: str  # "ready", "almost", "needs-work", "not-ready"
    label: str  # the verdict in words
    summary: str  # one sentence: why this verdict
    errors: int
    warnings: int
    deductions: list[Deduction] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "score": self.score,
            "verdict": self.verdict,
            "label": self.label,
            "summary": self.summary,
            "errors": self.errors,
            "warnings": self.warnings,
            "deductions": [d.to_dict() for d in self.deductions],
        }


def _first_sentence(text: str) -> str:
    """'A, e.g. B. More.' -> 'A, e.g. B' (does not stop at e.g. or i.e.)."""
    m = re.search(r"(?<!\be\.g)(?<!\bi\.e)\.(\s|$)", text)
    return (text[: m.start()] if m else text).strip()


def _rule_info() -> dict[str, tuple[str, str]]:
    from .registry import all_rules

    out = {}
    for r in all_rules():
        title = _first_sentence(r.description) if r.description else r.name
        out[r.id] = (title, r.module)
    return out


def rule_points(severity: Severity, count: int) -> int:
    first, more, cap = POINTS[severity]
    if count <= 0:
        return 0
    return min(cap, first + more * (count - 1))


def readiness(findings: Iterable[Finding]) -> Readiness:
    by_rule: dict[str, list[Finding]] = defaultdict(list)
    for f in findings:
        by_rule[f.rule_id].append(f)
    info = _rule_info()
    deductions = []
    errors = warnings = 0
    for rule_id, fs in by_rule.items():
        sev = max((f.severity for f in fs), key=lambda s: s.rank)
        n = sum(1 for f in fs if f.severity is sev)
        if sev is Severity.ERROR:
            errors += n
        elif sev is Severity.WARNING:
            warnings += n
        points = rule_points(sev, n)
        if not points:
            continue
        title, module = info.get(rule_id, (fs[0].message, rule_id.rstrip("0123456789").lower()))
        deductions.append(Deduction(rule_id, title, module, sev.value, n, points))
    deductions.sort(key=lambda d: (-d.points, d.rule))
    score = max(0, 100 - sum(d.points for d in deductions))

    if errors:
        verdict, label = "not-ready", "Not ready"
        summary = (
            f"Fix the {errors} error{'s' if errors > 1 else ''} first: errors are problems that can get a paper desk-rejected."
        )
    elif score >= READY:
        verdict, label = "ready", "Ready to submit"
        summary = "No errors" + (
            f" and only {warnings} minor warning{'s' if warnings > 1 else ''}."
            if warnings
            else " or warnings in what was checked."
        )
    elif score >= ALMOST:
        verdict, label = "almost", "Almost ready"
        summary = f"No errors, but {warnings} warning{'s' if warnings > 1 else ''} worth a look before you submit."
    else:
        verdict, label = "needs-work", "Needs work"
        summary = f"No errors, but {warnings} warnings add up. Start with the rules at the top of the list."
    return Readiness(score, verdict, label, summary, errors, warnings, deductions)


def coverage(
    kind: str, venue=None, identity: bool = False, ignore: Iterable[str] = (), skipped: Iterable[str] = ()
) -> list[dict]:
    """What was checked and what was not, one entry per rule module.

    status is "checked", "partial" (some rules could not run, see note) or "not-checked".
    """
    from .registry import all_rules

    ignore = {i.upper() for i in ignore}
    skipped = set(skipped)
    by_module: dict[str, list] = defaultdict(list)
    for r in all_rules():
        by_module[r.module].append(r)
    out = []
    for module, rules in by_module.items():
        ran = [r for r in rules if kind in r.kinds and r.id not in ignore and module not in skipped]
        status, note = ("checked" if ran else "not-checked"), ""
        if module == "citations" and module in skipped:
            note = (
                "References were not looked up. Run with --online (or tick the box in the web UI) to check that each one exists."
            )
        elif module in skipped:
            note = f"{venue.name} uses single-blind review, so author names are allowed." if venue else "Skipped for this venue."
        elif not any(kind in r.kinds for r in rules):
            note = "Needs the LaTeX source (.tex or .zip)." if kind == "pdf" else "Needs the PDF."
        elif module == "pages" and venue is None:
            status, note = "not-checked", "No venue picked, so there was no page or word limit to check against."
        elif module == "self-citation" and not identity:
            status, note = "not-checked", "Add your names (--identity, or the names field in the web UI) to count self-citations."
        elif module == "anonymity" and not identity:
            status, note = (
                "partial",
                "Only the author block, metadata, links and e-mails were checked. Add your names to search the whole paper.",
            )
        elif any(kind not in r.kinds for r in rules):
            other = "the LaTeX source (.tex or .zip)" if kind == "pdf" else "the PDF"
            status, note = "partial", f"Some of these checks need {other}."
        elif len(ran) < len(rules):
            not_run = [r.id for r in rules if r not in ran]
            ignored = [i for i in not_run if i in ignore]
            if ignored:
                status, note = "partial", "Turned off: " + ", ".join(ignored) + "."
        out.append({"module": module, "label": module_label(module), "status": status, "rules": len(ran), "note": note})
    order = list(MODULE_LABELS)
    out.sort(key=lambda c: (order.index(c["module"]) if c["module"] in order else len(order), c["module"]))
    return out


def report_entry(
    file: str, findings: list[Finding], ctx, kind: str, ignore: Iterable[str] = (), skipped: Iterable[str] = ()
) -> dict:
    """Everything the Markdown report, the web UI and the JSON output need about one checked file."""
    venue = ctx.venue
    out = []
    for f in findings:
        d = f.to_dict()
        d["location"] = str(f.location)
        out.append(d)
    return {
        "file": file,
        "venue": venue.label if venue else None,
        "venue_info": venue.to_dict() if venue else None,
        "skipped": sorted(skipped),
        "findings": out,
        "readiness": readiness(findings).to_dict(),
        "coverage": coverage(kind, venue, bool(ctx.identity), ignore, skipped),
    }
