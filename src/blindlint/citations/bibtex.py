"""A small BibTeX reader: enough to get title, authors, year and identifiers out of real-world .bib files.

No dependencies, so it also runs inside Pyodide. It handles nested braces, quoted values, `@string` macros and
`#` concatenation, and skips `@comment` and `@preamble`. Values are returned with LaTeX markup removed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_ACCENTS = {
    '"': {"a": "ä", "o": "ö", "u": "ü", "e": "ë", "i": "ï", "A": "Ä", "O": "Ö", "U": "Ü"},
    "'": {"a": "á", "e": "é", "i": "í", "o": "ó", "u": "ú", "y": "ý", "c": "ć", "n": "ń", "s": "ś", "z": "ź", "E": "É"},
    "`": {"a": "à", "e": "è", "i": "ì", "o": "ò", "u": "ù"},
    "^": {"a": "â", "e": "ê", "i": "î", "o": "ô", "u": "û"},
    "~": {"a": "ã", "n": "ñ", "o": "õ", "N": "Ñ"},
    "c": {"c": "ç", "s": "ş", "C": "Ç"},
    "v": {"c": "č", "s": "š", "z": "ž", "r": "ř", "e": "ě", "C": "Č", "S": "Š", "Z": "Ž"},
}
_SYMBOLS = {"ss": "ß", "o": "ø", "O": "Ø", "ae": "æ", "AE": "Æ", "aa": "å", "AA": "Å", "l": "ł", "L": "Ł", "i": "ı"}
_MONTHS = {m: m for m in ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")}


@dataclass
class BibEntry:
    type: str
    key: str
    fields: dict[str, str] = field(default_factory=dict)
    line: int = 1  # line of the "@" in the source file

    def get(self, name: str, default: str = "") -> str:
        return self.fields.get(name, default)


def latex_to_text(s: str) -> str:
    """Strip common LaTeX markup from a field value: accents, braces, \\emph{}, ~, --."""
    s = re.sub(r"\\([\"'`^~])\s*\{?\s*([A-Za-z])\s*\}?", lambda m: _ACCENTS.get(m.group(1), {}).get(m.group(2), m.group(2)), s)
    s = re.sub(r"\\([cv])\s*\{\s*([A-Za-z])\s*\}", lambda m: _ACCENTS[m.group(1)].get(m.group(2), m.group(2)), s)
    s = re.sub(r"\\(ss|ae|AE|aa|AA|o|O|l|L|i)(?![A-Za-z])\s*", lambda m: _SYMBOLS[m.group(1)], s)
    s = re.sub(r"\\(?:emph|textit|textbf|textsc|texttt|mathrm|mathcal|mathbf|url|text)\s*\{", "{", s)
    s = re.sub(r"\\&", "&", s)
    s = re.sub(r"\\[%$#_]", lambda m: m.group(0)[1], s)
    s = re.sub(r"\\[A-Za-z]+\s*", "", s)  # any other command: drop the name, keep its argument
    s = s.replace("~", " ").replace("---", "—").replace("--", "–")
    s = s.replace("{", "").replace("}", "").replace("$", "")
    return re.sub(r"\s+", " ", s).strip()


def parse_bibtex(src: str) -> list[BibEntry]:
    entries: list[BibEntry] = []
    strings: dict[str, str] = dict(_MONTHS)
    i = 0
    while True:
        at = src.find("@", i)
        if at < 0:
            break
        m = re.match(r"@\s*([A-Za-z]+)\s*([{(])", src[at:])
        if not m:
            i = at + 1
            continue
        etype = m.group(1).lower()
        open_ch = m.group(2)
        close_ch = "}" if open_ch == "{" else ")"
        body_start = at + m.end()
        body_end = _match_close(src, body_start, open_ch, close_ch)
        if body_end < 0:
            break
        body = src[body_start:body_end]
        i = body_end + 1
        if etype in ("comment", "preamble"):
            continue
        if etype == "string":
            for name, value in _parse_fields(body, strings):
                strings[name] = value
            continue
        key, _, rest = body.partition(",")
        fields = {name: latex_to_text(value) for name, value in _parse_fields(rest, strings)}
        line = src.count("\n", 0, at) + 1
        entries.append(BibEntry(etype, key.strip(), fields, line))
    return entries


def _match_close(src: str, start: int, open_ch: str, close_ch: str) -> int:
    depth = 1
    j = start
    while j < len(src):
        c = src[j]
        if c == "\\":
            j += 2  # an escaped brace does not count
            continue
        if c == open_ch:
            depth += 1
        elif c == close_ch:
            depth -= 1
            if depth == 0:
                return j
        j += 1
    return -1


def _parse_fields(body: str, strings: dict[str, str]):
    i, n = 0, len(body)
    while i < n:
        m = re.compile(r"\s*,?\s*([A-Za-z][\w:.+-]*)\s*=\s*").match(body, i)
        if not m:
            break
        name = m.group(1).lower()
        i = m.end()
        parts = []
        while i < n:
            c = body[i]
            if c == "{":
                end = _match_close(body, i + 1, "{", "}")
                if end < 0:
                    end = n - 1
                parts.append(body[i + 1 : end])
                i = end + 1
            elif c == '"':
                j = i + 1
                depth = 0
                while j < n and not (body[j] == '"' and depth == 0 and body[j - 1] != "\\"):
                    depth += body[j] == "{"
                    depth -= body[j] == "}"
                    j += 1
                parts.append(body[i + 1 : j])
                i = j + 1
            else:
                w = re.compile(r"[^\s,#}]+").match(body, i)
                if not w:
                    break
                token = w.group(0)
                parts.append(strings.get(token.lower(), token))
                i = w.end()
            ws = re.compile(r"\s*#\s*").match(body, i)
            if ws:
                i = ws.end()
                continue
            break
        yield name, "".join(parts)


def split_authors(field_value: str) -> list[str]:
    """Family names from a BibTeX author field ("Last, First and First Last and {Org}")."""
    out = []
    for name in re.split(r"\s+and\s+", field_value.strip()):
        name = name.strip()
        if not name or name.lower() == "others":
            continue
        if "," in name:
            family = name.split(",")[0]
        else:
            tokens = name.split()
            family = tokens[-1] if tokens else name
            # keep particles: "Ludwig van Beethoven" -> "van Beethoven"
            for k in range(len(tokens) - 1):
                if tokens[k][:1].islower():
                    family = " ".join(tokens[k:])
                    break
        out.append(family.strip())
    return out
