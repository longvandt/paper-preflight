"""Core data types shared by loaders, rules and reporters."""

from __future__ import annotations

import bisect
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Literal


class Severity(str, Enum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"

    @property
    def rank(self) -> int:
        return {"error": 2, "warning": 1, "info": 0}[self.value]


@dataclass(frozen=True)
class Location:
    file: str
    page: int | None = None  # 1-indexed PDF page
    line: int | None = None  # 1-indexed line in a .tex file
    where: str | None = None  # free-form, e.g. "metadata" or "link"

    def __str__(self) -> str:
        parts = []
        if self.page is not None:
            parts.append(f"page {self.page}")
        if self.line is not None:
            # In a multi-file LaTeX project the file matters: "chapters/intro.tex:12".
            parts.append(f"{self.file}:{self.line}" if self.file.endswith(".tex") else f"line {self.line}")
        if self.where:
            parts.append(self.where)
        return ", ".join(parts) or "document"


@dataclass
class Finding:
    rule_id: str
    severity: Severity
    message: str
    location: Location
    snippet: str | None = None
    hint: str | None = None

    def to_dict(self) -> dict:
        return {
            "rule": self.rule_id,
            "severity": self.severity.value,
            "message": self.message,
            "file": self.location.file,
            "page": self.location.page,
            "line": self.location.line,
            "where": self.location.where,
            "snippet": self.snippet,
            "hint": self.hint,
        }


@dataclass
class Chunk:
    """A piece of searchable text with enough context to map offsets back to a location."""

    text: str
    file: str
    page: int | None = None
    where: str | None = None
    line_starts: list[int] | None = None  # offsets of line starts, for .tex files

    def locate(self, offset: int) -> Location:
        line = None
        if self.line_starts is not None:
            line = bisect.bisect_right(self.line_starts, offset)
        return Location(self.file, page=self.page, line=line, where=self.where)


@dataclass
class Document:
    path: Path
    kind: Literal["pdf", "tex", "bib"]
    pages: list[str] = field(default_factory=list)  # raw page text (PDF only)
    metadata: dict[str, str] = field(default_factory=dict)  # PDF info dictionary
    xmp: str | None = None  # raw XMP packet (PDF only)
    links: list[tuple[int, str]] = field(default_factory=list)  # (page, URI) from link annotations
    tex_files: dict[str, str] = field(default_factory=dict)  # relative name -> comment-stripped source (raw for .bib)

    @property
    def name(self) -> str:
        return str(self.path)

    def chunks(self, include_meta: bool = True) -> list[Chunk]:
        """Text units that regex-based rules scan."""
        out: list[Chunk] = []
        if self.kind == "pdf":
            for i, raw in enumerate(self.pages, start=1):
                out.append(Chunk(normalize_pdf_text(raw), self.name, page=i))
            if include_meta:
                for page, uri in self.links:
                    out.append(Chunk(uri, self.name, page=page, where="hyperlink"))
                meta = " | ".join(f"{k}: {v}" for k, v in self.metadata.items() if v)
                if meta:
                    out.append(Chunk(meta, self.name, where="PDF metadata"))
                if self.xmp:
                    out.append(Chunk(self.xmp, self.name, where="XMP metadata"))
        else:
            for rel, src in self.tex_files.items():
                starts = [0] + [i + 1 for i, c in enumerate(src) if c == "\n"]
                out.append(Chunk(src, rel, line_starts=starts))
        return out


def normalize_pdf_text(raw: str) -> str:
    """Undo line-break hyphenation and collapse whitespace so phrases match across lines."""
    import re

    text = re.sub(r"(\w)-\n(\w)", r"\1\2", raw)
    text = re.sub(r"\s+", " ", text)
    return text.strip()
