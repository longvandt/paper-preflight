"""Rule registry.

A rule is a function that takes a Document and a Context and yields Findings.
Built-in rules live in ``blindlint.rules``. Third-party packages can add
rules by exposing a module under the ``blindlint.rules`` entry-point group;
importing that module must register its rules with the ``@rule`` decorator.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from .model import Document, Finding, Severity
from .numbers.results import NumbersSettings
from .venues import Venue

ENTRY_POINT_GROUP = "blindlint.rules"
BUILTIN_MODULES = (
    "blindlint.rules.anonymity",
    "blindlint.rules.pages",
    "blindlint.rules.words",
    "blindlint.rules.numbers",
    "blindlint.rules.notation",
    "blindlint.rules.citations",
)


@dataclass
class Context:
    venue: Venue | None = None
    identity: list[str] = field(default_factory=list)  # names, affiliations, handles to search for
    allow_urls: list[str] = field(default_factory=list)  # substrings of URLs that are fine to keep
    numbers: NumbersSettings = field(default_factory=NumbersSettings)  # result files for the NUM rules
    # Online checks (CITE rules). Off by default: without `online`, nothing touches the network.
    online: bool = False
    citations: Any = None  # citations.sources.Settings; None means defaults
    ignore_refs: list[str] = field(default_factory=list)  # BibTeX keys or title fragments not to look up
    no_cache: bool = False
    fetch: Callable | None = None  # Request -> Response; tests and the web UI swap in their own
    progress: Callable | None = None  # (i, n, reference) -> None


RuleFunc = Callable[[Document, Context], Iterable[Finding]]


@dataclass(frozen=True)
class Rule:
    id: str
    name: str
    module: str
    severity: Severity  # default severity, used in docs and `blindlint rules`
    description: str
    kinds: frozenset[str]
    func: RuleFunc

    def run(self, doc: Document, ctx: Context) -> list[Finding]:
        if doc.kind not in self.kinds:
            return []
        return list(self.func(doc, ctx))


_RULES: dict[str, Rule] = {}
_loaded = False


def rule(id: str, name: str, module: str, severity: str, description: str, kinds=("pdf", "tex")):
    def deco(func: RuleFunc) -> RuleFunc:
        if id in _RULES and _RULES[id].func is not func:
            raise ValueError(f"duplicate rule id {id}")
        _RULES[id] = Rule(id, name, module, Severity(severity), description, frozenset(kinds), func)
        return func

    return deco


def all_rules() -> list[Rule]:
    global _loaded
    if not _loaded:
        for mod in BUILTIN_MODULES:
            importlib.import_module(mod)
        try:
            from importlib.metadata import entry_points

            for ep in entry_points(group=ENTRY_POINT_GROUP):
                ep.load()
        except Exception:  # a broken plugin must not break the core checks
            pass
        _loaded = True
    return sorted(_RULES.values(), key=lambda r: r.id)
