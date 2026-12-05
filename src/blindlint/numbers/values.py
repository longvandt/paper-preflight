"""Printed numbers and how they compare with a result value."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import ROUND_DOWN, ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal, InvalidOperation


@dataclass(frozen=True)
class Printed:
    """A number as the paper prints it. `value` keeps the printed digits, so "93.40" remembers two decimals."""

    value: Decimal
    percent: bool = False

    @property
    def quantum(self) -> Decimal:
        """One unit in the last printed digit: 0.1 for "93.4", 1E-4 for "1.2e-3"."""
        return Decimal(1).scaleb(self.value.as_tuple().exponent)

    def __str__(self) -> str:
        return _plain(self.value) + ("%" if self.percent else "")


_SCI_TIMES_RE = re.compile(r"\\(?:times|cdot)\s*10\s*\^\s*\{?\s*([+-−]?\s*\d+)\s*\}?")
_NUMBER_RE = re.compile(r"^[+-]?(?:\d+(?:,\d{3})*(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")


def parse_printed(text: str) -> Printed | None:
    """Read a number written in LaTeX or extracted from a PDF. Returns None if it is not a single number."""
    s = text.strip()
    percent = bool(re.search(r"\\?%|\\percent\b", s))
    s = _SCI_TIMES_RE.sub(lambda m: "e" + re.sub(r"\s", "", m.group(1)).replace("−", "-"), s)
    s = re.sub(r"\\(?:textbf|textit|mathbf|mathrm|emph|underline|textsc|text|num|boldsymbol|bm)\b", "", s)
    s = s.replace("{,}", ",").replace("\\,", "").replace("\\!", "").replace("~", "")
    s = re.sub(r"\\?%|\\percent\b", "", s)
    s = s.replace("−", "-").replace("–", "-").replace("\u2009", "").replace("\u00a0", "")
    s = re.sub(r"[\s${}]", "", s)
    s = s.replace("\\phantom0", "")
    if not _NUMBER_RE.match(s):
        return None
    try:
        value = Decimal(s.replace(",", ""))
    except InvalidOperation:
        return None
    return Printed(value, percent)


def to_decimal(value) -> Decimal | None:
    """A result value (float, int or numeric string) as a Decimal with the digits Python would print."""
    if isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, (int, float)):
        if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
            return None
        return Decimal(repr(value))
    if isinstance(value, str):
        p = parse_printed(value)
        return p.value if p else None
    return None


@dataclass(frozen=True)
class Verdict:
    ok: bool
    kind: str  # "match", "truncated", "double-rounded", "mismatch"
    expected: Decimal  # the result value after scaling, before rounding
    rounded: Decimal  # the result value rounded to the printed precision
    hint_scale: int | None = None  # 100 or -100 if the value matches after scaling by 100 (fraction vs percent)


def compare(printed: Printed, result: Decimal, scale: Decimal = Decimal(1), tol: Decimal = Decimal(0)) -> Verdict:
    """Is `printed` what you get by rounding `result * scale` to the printed number of digits?"""
    expected = result * scale
    q = printed.quantum
    rounded = expected.quantize(q, ROUND_HALF_UP)
    p = printed.value
    if p in (rounded, expected.quantize(q, ROUND_HALF_EVEN)) or abs(p - expected) <= tol:
        return Verdict(True, "match", expected, rounded)
    if p == expected.quantize(q, ROUND_DOWN) and expected != expected.quantize(q, ROUND_DOWN):
        return Verdict(False, "truncated", expected, rounded)
    finer = expected.quantize(q / 10, ROUND_HALF_UP)
    if p == finer.quantize(q, ROUND_HALF_UP):
        return Verdict(False, "double-rounded", expected, rounded)
    hint = None
    for factor in (100, -100):
        alt = expected * 100 if factor > 0 else expected / 100
        if p in (alt.quantize(q, ROUND_HALF_UP), alt.quantize(q, ROUND_HALF_EVEN)):
            hint = factor
            break
    return Verdict(False, "mismatch", expected, rounded, hint)


def consistent(a: Printed, b: Printed, scale_a: Decimal = Decimal(1), scale_b: Decimal = Decimal(1)) -> bool:
    """Could both printed numbers be roundings of the same value? ("93.42" and "93.4" yes, "93.5" no.)"""
    va, vb = a.value / scale_a, b.value / scale_b
    qa, qb = a.quantum / scale_a, b.quantum / scale_b
    # Each printed number stands for an interval of width one unit in its last digit; they must overlap. Intervals
    # that only touch (93.4 and 93.5 share 93.45) count as different: a result of exactly 93.45 is rare.
    return abs(va - vb) < (qa + qb) / 2


def fmt(d: Decimal) -> str:
    return _plain(d)


def fmt_exact(d: Decimal) -> str:
    """A computed value without the trailing zeros that Decimal arithmetic adds: 93.44900 -> 93.449."""
    s = _plain(d)
    return s.rstrip("0").rstrip(".") if "." in s else s


def _plain(d: Decimal) -> str:
    s = format(d, "f")
    if "." in s and d.as_tuple().exponent < -12:  # tiny values printed with sci notation keep their digits
        return format(d.normalize(), "g")
    return s
