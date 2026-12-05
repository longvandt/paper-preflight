"""Built-in rule modules. Each module registers its rules on import."""

import re

from ..model import Chunk, Finding, Severity


def snippet(text: str, start: int, end: int, width: int = 40) -> str:
    a = max(0, start - width)
    b = min(len(text), end + width)
    s = re.sub(r"\s+", " ", text[a:b]).strip()
    return ("…" if a > 0 else "") + s + ("…" if b < len(text) else "")


def finding_at(
    rule_id: str,
    severity: str,
    message: str,
    chunk: Chunk,
    match: re.Match,
    hint: str | None = None,
) -> Finding:
    return Finding(
        rule_id=rule_id,
        severity=Severity(severity),
        message=message,
        location=chunk.locate(match.start()),
        snippet=snippet(chunk.text, match.start(), match.end()),
        hint=hint,
    )


def phrase_regex(phrase: str) -> re.Pattern:
    """Case-insensitive, whitespace-tolerant, whole-word pattern for a literal phrase."""
    words = [re.escape(w) for w in phrase.split()]
    return re.compile(r"(?<!\w)" + r"\s+".join(words) + r"(?!\w)", re.IGNORECASE)
