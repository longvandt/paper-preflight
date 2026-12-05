"""Find `\\pfnum`, `\\pfresults` and table cells in LaTeX source (comments already stripped by the loader)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from .values import Printed, parse_printed

# \pfnum[options]{key}{printed}. The printed value may hold one level of braces: {93{,}4}, \textbf{93.4}.
_BR = r"(?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*"
PFNUM_RE = re.compile(r"\\pfnum\s*(?:\[([^\]]*)\])?\s*\{([^{}]*)\}\s*\{(" + _BR + r")\}")
PFRESULTS_RE = re.compile(r"\\pfresults\s*(?:\[([^\]]*)\])?\s*\{([^{}]+)\}")
ABSTRACT_RE = re.compile(r"\\begin\{abstract\}(.*?)\\end\{abstract\}", re.S)
TABLE_ENV_RE = re.compile(r"\\begin\{(tabular\*?|tabularx|tabulary|longtable|tblr|NiceTabular|array)\}", re.S)

LATEX_SNIPPET = r"""% blindlint: numbers with provenance. Both commands print nothing extra.
\providecommand{\pfnum}[3][]{#3}      % \pfnum[scale=100]{results.test.acc}{93.4}
\providecommand{\pfresults}[2][]{}    % \pfresults{results/main.json}  or  \pfresults[prefix]{runs/}"""


@dataclass
class PfNum:
    file: str
    offset: int
    end: int
    key: str
    raw: str
    printed: Printed | None
    scale: Decimal
    tol: Decimal | None
    error: str | None = None


@dataclass
class PfResults:
    file: str
    offset: int
    path: str
    prefix: str | None


def _options(text: str) -> tuple[dict[str, str], str | None]:
    opts: dict[str, str] = {}
    for part in (text or "").split(","):
        part = part.strip()
        if not part:
            continue
        if "=" in part:
            k, v = part.split("=", 1)
            opts[k.strip().lower()] = v.strip()
        elif part.lower() in ("percent", "pct", "x100"):
            opts["scale"] = "100"
        else:
            return opts, f"unknown \\pfnum option {part!r}"
    unknown = set(opts) - {"scale", "tol"}
    if unknown:
        return opts, f"unknown \\pfnum option {sorted(unknown)[0]!r} (known: scale, tol)"
    return opts, None


def find_pfnums(file: str, src: str) -> list[PfNum]:
    out = []
    for m in PFNUM_RE.finditer(src):
        opts, err = _options(m.group(1))
        scale, tol = Decimal(1), None
        try:
            if "scale" in opts:
                scale = Decimal(opts["scale"])
            if "tol" in opts:
                tol = Decimal(opts["tol"])
        except InvalidOperation:
            err = err or f"\\pfnum option is not a number: {m.group(1)!r}"
        raw = m.group(3)
        printed = parse_printed(raw)
        if printed is None and not err:
            err = f"\\pfnum value is not a single number: {raw!r}"
        out.append(PfNum(file, m.start(), m.end(), m.group(2).strip(), raw, printed, scale, tol, err))
    return out


def find_pfresults(file: str, src: str) -> list[PfResults]:
    out = []
    for m in PFRESULTS_RE.finditer(src):
        prefix = m.group(1).strip() if m.group(1) is not None else None
        for path in m.group(2).split(","):
            if path.strip():
                out.append(PfResults(file, m.start(), path.strip(), prefix))
    return out


def replace_pfnums(src: str, placeholder: str | None = None) -> str:
    """Replace each \\pfnum by its printed value (or by a placeholder of the same length, keeping offsets)."""

    def sub(m: re.Match) -> str:
        if placeholder is None:
            return m.group(3)
        return placeholder * (m.end() - m.start())

    return PFNUM_RE.sub(sub, src)


# ------------------------------------------------------------------------------------------------ tables


@dataclass
class Cell:
    text: str
    offset: int  # offset of the cell start in the file
    row: int
    col: int
    header: bool = False  # in a row above the first \midrule or \hline that follows table content


@dataclass
class Table:
    file: str
    offset: int
    end: int
    cells: list[Cell]


def _matching_brace(src: str, i: int) -> int:
    """Index after the group that starts at src[i] == '{' (or i if there is no group)."""
    if i >= len(src) or src[i] != "{":
        return i
    depth = 0
    for j in range(i, len(src)):
        c = src[j]
        if c == "\\":
            continue
        if c == "{" and (j == 0 or src[j - 1] != "\\"):
            depth += 1
        elif c == "}" and src[j - 1] != "\\":
            depth -= 1
            if depth == 0:
                return j + 1
    return len(src)


_RULE_CMDS_RE = re.compile(
    r"\\(?:hline|toprule|midrule|bottomrule|specialrule\{[^}]*\}\{[^}]*\}\{[^}]*\}|cmidrule(?:\([^)]*\))?\{[^}]*\}|cline\{[^}]*\}"
    r"|addlinespace(?:\[[^\]]*\])?|rowcolor(?:\[[^\]]*\])?\{[^}]*\}|endhead|endfirsthead|endfoot|endlastfoot|noalign\{[^}]*\}|hdashline|morecmidrules)"
)
_MULTICOL_RE = re.compile(r"\\multicolumn\s*\{\s*(\d+)\s*\}")


def find_tables(file: str, src: str) -> list[Table]:
    tables = []
    for m in TABLE_ENV_RE.finditer(src):
        env = m.group(1)
        i = m.end()
        # Skip the arguments: tabular* and tabularx take a width first, then the column spec.
        for _ in range(2 if env in ("tabular*", "tabularx", "tabulary") else 1):
            while i < len(src) and src[i] in " \n\t":
                i += 1
            if i < len(src) and src[i] == "[":
                close = src.find("]", i)
                i = close + 1 if close != -1 else i
                while i < len(src) and src[i] in " \n\t":
                    i += 1
            i = _matching_brace(src, i)
        end_m = re.compile(r"\\end\{" + re.escape(env) + r"\}").search(src, i)
        end = end_m.start() if end_m else len(src)
        tables.append(Table(file, m.start(), end, _cells(src, i, end)))
    return tables


def _cells(src: str, start: int, end: int) -> list[Cell]:
    cells: list[Cell] = []
    body = src[start:end]
    row = 0
    row_start = 0
    # Split rows on \\ (and \tabularnewline), keeping offsets.
    header_rows: int | None = None
    for rm in list(re.finditer(r"\\\\(?:\s*\[[^\]]*\])?|\\tabularnewline", body)) + [None]:
        row_end = rm.start() if rm else len(body)
        row_text = body[row_start:row_end]
        if header_rows is None and row > 0 and re.match(r"\s*\\(?:midrule|hline)\b", row_text):
            header_rows = row
        if _RULE_CMDS_RE.sub("", row_text).strip():
            col = 0
            cell_start = 0
            parts = []
            depth = 0
            for j, c in enumerate(row_text):
                if c == "{":
                    depth += 1
                elif c == "}":
                    depth -= 1
                elif c == "&" and depth == 0 and (j == 0 or row_text[j - 1] != "\\"):
                    parts.append((cell_start, row_text[cell_start:j]))
                    cell_start = j + 1
            parts.append((cell_start, row_text[cell_start:]))
            for off, text in parts:
                cleaned = _RULE_CMDS_RE.sub("", text)
                cells.append(Cell(cleaned, start + row_start + off, row, col))
                mc = _MULTICOL_RE.search(text)
                col += int(mc.group(1)) if mc else 1
            row += 1
        row_start = rm.end() if rm else len(body)
    for c in cells:
        c.header = header_rows is not None and c.row < header_rows
    return cells


# A number in running text or a cell: optional sign, digits with optional decimals, optional percent sign.
NUM_TOKEN_RE = re.compile(
    r"(?<![\w.\\^_-])[-−]?\d{1,3}(?:(?:,|\{,\})\d{3})*(?:\.\d+)?(?:\s*\\?%)?(?![\w.]|\s*(?:pt|em|ex|cm|mm|in|bp)\b)"
)


def cell_numbers(text: str) -> list[tuple[int, str]]:
    """Numbers in a table cell, skipping column-spec-like and layout arguments (\\hspace{2pt}, \\multirow{3}...)."""
    cleaned = re.sub(
        r"\\(?:multicolumn|multirow)\s*\{[^}]*\}\s*(?:\{[^}]*\}\s*)?(?:\[[^\]]*\])?", lambda m: " " * len(m.group(0)), text
    )
    cleaned = re.sub(
        r"\\(?:hspace|vspace|rule|raisebox|resizebox|scalebox|cite\w*|ref|eqref|label|includegraphics|color|textcolor|cellcolor|setlength|arraystretch|fontsize)\*?\s*(?:\[[^\]]*\])?\s*\{[^}]*\}(?:\s*\{[^}]*\})?",
        lambda m: " " * len(m.group(0)),
        cleaned,
    )
    return [(m.start(), m.group(0)) for m in NUM_TOKEN_RE.finditer(cleaned)]


def first_cell_value(text: str) -> tuple[int, Printed] | None:
    """The main number of a cell: the first one, so "93.4 $\\pm$ 0.2" gives 93.4."""
    for off, tok in cell_numbers(text):
        p = parse_printed(tok)
        if p is not None:
            return off, p
    return None


_DECOR_RE = re.compile(
    r"\\(?:cellcolor|rowcolor|color)\s*(?:\[[^\]]*\])?\s*\{[^}]*\}"  # colours
    r"|\\(?:textbf|textit|underline|emph|mathbf|boldmath|bm|boldsymbol|mathit|mathrm|text|textrm|bfseries|itshape|uline|uwave|best|second)\b"
    r"|\\phantom\s*\{[^}]*\}|\\(?:,|;|!| )"
    r"|[\^_]\s*(?:\{[^}]*\}|\\\w+|\S)"  # superscript markers: ^{\dagger}, ^*
    r"|\\(?:dagger|ddagger|ast|star)\b|[*†‡]"
)
_SPREAD_RE = re.compile(r"(?:\\pm|±|\\mypm)\s*\$?\s*[\d.]+.*$|\(\s*[\d.]+\s*\)\s*$", re.S)


def pure_cell_value(text: str) -> Printed | None:
    """The number in a cell that holds only a number (plus bold, colour, ± spread or a footnote mark), else None.

    "\\textbf{93.4} $\\pm$ 0.2" gives 93.4; "Logit temp 0.6", "0.3-0.7" and "$\\approx 0.1$" give None.
    """
    s = _SPREAD_RE.sub("", text)
    for _ in range(2):
        s = _DECOR_RE.sub("", s)
    s = s.replace("$", "").replace("{", "").replace("}", "").strip()
    return parse_printed(s) if s else None
