"""Venue rules: page and word limits, review type and required sections.

Each venue is one small TOML file in ``venues/data/`` (see CONTRIBUTING.md for the format). Every file records
where its numbers come from and the date someone checked them against that page; a venue without a ``checked``
date is marked unverified everywhere it is shown. Calls for papers change every year: if you are submitting
somewhere, re-read the official call and open a pull request if anything here is out of date.
"""

from __future__ import annotations

import difflib
import re
import sys
from dataclasses import dataclass
from pathlib import Path

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

DATA_DIR = Path(__file__).parent / "data"

# Headings after which text never counts toward a page limit, at any venue.
REFERENCE_HEADINGS = ("References", "Bibliography")
# Also exempt, unless the venue counts appendices toward the limit (appendix_counts = true).
APPENDIX_HEADINGS = ("Appendix", "Appendices", "Supplementary Material")
ALWAYS_EXEMPT = REFERENCE_HEADINGS + APPENDIX_HEADINGS

REVIEW_TYPES = ("double-blind", "single-blind", "open")
KINDS = ("conference", "journal", "workshop")
FIELDS = {
    "ml": "Machine learning",
    "nlp": "Natural language processing",
    "cv": "Computer vision",
    "ai": "Artificial intelligence",
    "robotics": "Robotics",
    "speech": "Speech and signal processing",
    "data-mining": "Data mining",
    "ir": "Information retrieval and the web",
    "databases": "Databases",
    "systems": "Systems",
    "networking": "Networking",
    "security": "Security and privacy",
    "se": "Software engineering",
    "hci": "Human-computer interaction",
    "graphics": "Graphics",
    "theory": "Theory",
    "pl": "Programming languages",
    "multimedia": "Multimedia",
    "medical": "Medical imaging and health",
    "bio": "Bioinformatics and computational biology",
    "society": "AI, ethics and society",
    "econ": "Economics and computation",
    "science": "General science",
}
SEVERITIES = ("error", "warning", "info")


@dataclass(frozen=True)
class Venue:
    key: str  # plain name, e.g. "iclr"; rules follow the latest call that was checked
    name: str
    max_pages: int | None = None  # pages of main text (before references and other exempt sections); None = no limit
    full_name: str = ""
    kind: str = "conference"
    fields: tuple[str, ...] = ()
    rules_year: str = ""  # edition whose call for papers the numbers come from
    review: str = "double-blind"
    # Whole PDF, references included, when the venue caps it (AAAI: 7 pages of content, 9 in total).
    max_total_pages: int | None = None
    # True when appendices count toward max_pages (only the references are free).
    appendix_counts: bool = False
    # Words of main text (after the abstract, before the references and other exempt sections), for venues that
    # count words instead of, or as well as, pages (Nature: about 3,000 words; Nature puts Methods after the cap).
    max_words: int | None = None
    max_abstract_words: int | None = None
    # Headings that may sit between the main text and the references without counting.
    exempt_headings: tuple[str, ...] = ()
    # (heading, severity, why) that must appear somewhere in the submission.
    required_sections: tuple[tuple[str, str, str], ...] = ()
    aliases: tuple[str, ...] = ()
    source: str = ""
    checked: str = ""  # date the numbers were checked against `source`; empty = unverified
    notes: str = ""
    # Set when `source` could not be read directly and the numbers were checked against an archived copy of it
    # (a Wayback Machine snapshot or the venue's own template), so readers know how fresh the check is.
    archive: str = ""

    @property
    def verified(self) -> bool:
        return bool(self.checked)

    @property
    def label(self) -> str:
        if self.max_pages is None:
            size = "" if self.max_words else "no page limit"
        elif self.max_total_pages == self.max_pages:
            size = f"{self.max_pages} pages in total"
        elif self.max_total_pages:
            size = f"{self.max_pages} pages, {self.max_total_pages} in total"
        else:
            size = f"{self.max_pages} pages"
        if self.max_words:
            size = ", ".join(x for x in (size, f"{self.max_words:,} words") if x)
        year = f", {self.rules_year} rules" if self.rules_year else ""
        return f"{self.name} ({size}{year})"

    @property
    def all_exempt(self) -> tuple[str, ...]:
        base = REFERENCE_HEADINGS if self.appendix_counts else ALWAYS_EXEMPT
        return base + self.exempt_headings

    def to_dict(self) -> dict:
        return {
            "key": self.key,
            "name": self.name,
            "full_name": self.full_name,
            "label": self.label,
            "kind": self.kind,
            "fields": list(self.fields),
            "rules_year": self.rules_year,
            "review": self.review,
            "max_pages": self.max_pages,
            "max_total_pages": self.max_total_pages,
            "appendix_counts": self.appendix_counts,
            "max_words": self.max_words,
            "max_abstract_words": self.max_abstract_words,
            "exempt_headings": list(self.exempt_headings),
            "required_sections": [{"heading": h, "severity": s, "why": w} for h, s, w in self.required_sections],
            "aliases": list(self.aliases),
            "source": self.source,
            "checked": self.checked,
            "verified": self.verified,
            "notes": self.notes,
            "archive": self.archive,
        }


class VenueFileError(ValueError):
    pass


_KEY = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ALLOWED = {
    "name": str,
    "full_name": str,
    "kind": str,
    "fields": list,
    "rules_year": str,
    "review": str,
    "max_pages": int,
    "max_total_pages": int,
    "appendix_counts": bool,
    "max_words": int,
    "max_abstract_words": int,
    "exempt_headings": list,
    "required_sections": list,
    "aliases": list,
    "source": str,
    "checked": str,
    "notes": str,
    "archive": str,
}
_REQUIRED = ("name", "full_name", "fields", "review", "source")


def _normalize(key: str) -> str:
    k = re.sub(r"[\s_]+", "-", key.strip().lower())
    k = re.sub(r"-?(?:19|20)\d{2}(?=$|-)", "", k).strip("-")  # drop a year: iclr2027, iclr-2027, acl-2026-short
    return k


def parse_venue(key: str, data: dict) -> Venue:
    """Check one venue file's contents against the schema and build a Venue. Raises VenueFileError."""
    problems = []
    if not _KEY.match(key):
        problems.append(f"file name {key!r} must be lowercase letters, digits and dashes (e.g. iclr.toml, acl-short.toml)")
    for k in sorted(set(data) - set(_ALLOWED)):
        problems.append(f"unknown field {k!r}")
    for k in _REQUIRED:
        if k not in data:
            problems.append(f"missing required field {k!r}")
    for k, typ in _ALLOWED.items():
        if k in data and (not isinstance(data[k], typ) or (typ is int and isinstance(data[k], bool))):
            problems.append(f"{k!r} must be a {typ.__name__}")
    if problems:
        raise VenueFileError(f"{key}: " + "; ".join(problems))

    if data.get("kind", "conference") not in KINDS:
        problems.append(f"kind must be one of {', '.join(KINDS)}")
    if data["review"] not in REVIEW_TYPES:
        problems.append(f"review must be one of {', '.join(REVIEW_TYPES)}")
    unknown_fields = [f for f in data["fields"] if f not in FIELDS]
    if not data["fields"] or unknown_fields:
        problems.append(f"fields must be a non-empty list from: {', '.join(FIELDS)}")
    for k in ("max_pages", "max_total_pages", "max_words", "max_abstract_words"):
        if k in data and data[k] <= 0:
            problems.append(f"{k} must be positive")
    if "max_total_pages" in data and data["max_total_pages"] < data.get("max_pages", 0):
        problems.append("max_total_pages must not be smaller than max_pages")
    if "max_total_pages" in data and "max_pages" not in data:
        problems.append("max_total_pages needs max_pages")
    if not data["source"].startswith("https://"):
        problems.append("source must be an https:// link to the official call for papers or author guide")
    if data.get("archive") and not data["archive"].startswith("https://"):
        problems.append("archive must be an https:// link to the archived copy that was checked")
    if data.get("archive") and not data.get("checked"):
        problems.append("archive needs checked (the date you read the archived copy)")
    if data.get("checked") and not _DATE.match(data["checked"]):
        problems.append("checked must be a date like 2026-12-04 (or leave it out if nobody has checked)")
    if data.get("rules_year") and not re.fullmatch(r"(19|20)\d\d", data["rules_year"]):
        problems.append("rules_year must be a year like 2027")
    for x in data.get("exempt_headings", []) + data.get("aliases", []):
        if not isinstance(x, str) or not x.strip():
            problems.append("exempt_headings and aliases must be lists of non-empty strings")
            break
    for a in data.get("aliases", []):
        if isinstance(a, str) and _normalize(a) != a:
            problems.append(f"alias {a!r} must be lowercase with dashes and no year, e.g. {_normalize(a)!r}")
    required = []
    for i, s in enumerate(data.get("required_sections", [])):
        if not isinstance(s, dict) or set(s) != {"heading", "severity", "why"}:
            problems.append(f"required_sections[{i}] needs exactly heading, severity and why")
            continue
        if s["severity"] not in SEVERITIES:
            problems.append(f"required_sections[{i}].severity must be one of {', '.join(SEVERITIES)}")
        required.append((s["heading"], s["severity"], s["why"]))
    if problems:
        raise VenueFileError(f"{key}: " + "; ".join(problems))

    return Venue(
        key=key,
        name=data["name"],
        full_name=data["full_name"],
        max_pages=data.get("max_pages"),
        kind=data.get("kind", "conference"),
        fields=tuple(data["fields"]),
        rules_year=data.get("rules_year", ""),
        review=data["review"],
        max_total_pages=data.get("max_total_pages"),
        appendix_counts=data.get("appendix_counts", False),
        max_words=data.get("max_words"),
        max_abstract_words=data.get("max_abstract_words"),
        exempt_headings=tuple(data.get("exempt_headings", ())),
        required_sections=tuple(required),
        aliases=tuple(data.get("aliases", ())),
        source=data["source"],
        checked=data.get("checked", ""),
        notes=data.get("notes", ""),
        archive=data.get("archive", ""),
    )


def load_venue_file(path: Path) -> Venue:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise VenueFileError(f"{path.name}: {e}") from e
    return parse_venue(path.stem, data)


def load_venues(directory: Path = DATA_DIR) -> dict[str, Venue]:
    venues: dict[str, Venue] = {}
    for path in sorted(directory.glob("*.toml")):
        v = load_venue_file(path)
        venues[v.key] = v
    _check_aliases(venues)
    return dict(sorted(venues.items(), key=lambda kv: kv[1].name.lower()))


def _check_aliases(venues: dict[str, Venue]) -> None:
    owner: dict[str, str] = {}
    for v in venues.values():
        for a in v.aliases:
            if a in venues:
                raise VenueFileError(f"{v.key}: alias {a!r} is already a venue key")
            if a in owner:
                raise VenueFileError(f"{v.key}: alias {a!r} is already used by {owner[a]}")
            owner[a] = v.key


VENUES: dict[str, Venue] = load_venues()
ALIASES: dict[str, str] = {a: v.key for v in VENUES.values() for a in v.aliases}


def custom_venue(max_pages: int) -> Venue:
    return Venue(key=f"custom-{max_pages}", name=f"custom ({max_pages} pages)", max_pages=max_pages, review="double-blind")


def get_venue(key: str) -> Venue:
    """Look up a venue by plain name ("iclr"), alias ("arr"), or with a year ("iclr2027", "ICLR 2027").

    A year is accepted for convenience but does not select older rules: each venue holds the latest call checked.
    """
    k = _normalize(key)
    k = ALIASES.get(k, k)
    if k in VENUES:
        return VENUES[k]
    hits = search_venues(key, limit=3)
    hint = f"did you mean {', '.join(v.key for v in hits)}?" if hits else "`blindlint venues --search WORD` finds one"
    raise KeyError(f"unknown venue {key!r}; {hint} (or use --max-pages N)")


def _words(v: Venue) -> list[str]:
    return [v.key, *v.aliases, v.name.lower(), v.full_name.lower()]


def search_venues(query: str, limit: int | None = None, field: str | None = None) -> list[Venue]:
    """Venues matching `query`, best first: exact name or alias, then prefix, then substring, then close spellings.

    Words in the query must all match (``"web conference"``); a year in the query is ignored. Field names
    (``"nlp"``, ``"robotics"``) and full names (``"learning representations"``) match too.
    """
    pool = [v for v in VENUES.values() if field is None or field in v.fields]
    q = _normalize(query)
    if not q:
        return pool[:limit] if limit else pool
    terms = [t for t in re.split(r"[\s\-]+", q) if t]
    phrase = " ".join(terms)
    scored = []
    for v in pool:
        names = [v.key, *v.aliases]
        hay = " ".join(_words(v) + list(v.fields) + [FIELDS[f].lower() for f in v.fields])
        if q in names:
            score = 100
        elif any(n.startswith(q) for n in names) or v.name.lower().startswith(q.replace("-", " ")):
            score = 80
        elif phrase in " ".join(_words(v)):
            score = 70
        elif all(t in hay for t in terms):
            score = 60 if any(t in " ".join(_words(v)) for t in terms) else 40
        else:
            close = max(difflib.SequenceMatcher(None, q, n).ratio() for n in names + [v.name.lower()])
            if close < 0.75:
                continue
            score = int(close * 30)
        scored.append((-score, v.name.lower(), v))
    out = [v for *_, v in sorted(scored, key=lambda t: (t[0], t[1]))]
    return out[:limit] if limit else out
