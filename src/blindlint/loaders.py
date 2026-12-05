"""Turn a PDF file or a LaTeX project into a Document."""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path

from .model import Document


class LoadError(Exception):
    pass


def load(path: str | Path) -> Document:
    p = Path(path)
    if not p.exists():
        raise LoadError(f"{p}: no such file or directory")
    if p.is_dir():
        return load_tex(p)
    suffix = p.suffix.lower()
    if suffix == ".pdf":
        return load_pdf(p)
    if suffix == ".tex":
        return load_tex(p)
    if suffix == ".bib":
        return Document(path=p, kind="bib", tex_files={p.name: _read(p)})
    raise LoadError(f"{p}: expected a .pdf, .tex or .bib file, or a LaTeX project directory")


# --------------------------------------------------------------------------- PDF


def load_pdf(path: Path) -> Document:
    try:
        from pypdf import PdfReader
    except ImportError as e:  # pragma: no cover
        raise LoadError("pypdf is required to read PDFs: pip install pypdf") from e

    try:
        reader = PdfReader(str(path))
    except Exception as e:  # pypdf raises many types
        raise LoadError(f"{path}: could not read PDF ({e})") from e

    pages: list[str] = []
    links: list[tuple[int, str]] = []
    for i, page in enumerate(reader.pages, start=1):
        try:
            pages.append(fix_accents(page.extract_text() or ""))
        except Exception:
            pages.append("")
        links.extend((i, uri) for uri in _page_uris(page))

    metadata: dict[str, str] = {}
    try:
        for key, value in (reader.metadata or {}).items():
            metadata[str(key).lstrip("/")] = str(value)
    except Exception:
        pass

    xmp = None
    try:
        root = reader.trailer["/Root"]
        if "/Metadata" in root:
            xmp = root["/Metadata"].get_object().get_data().decode("utf-8", "replace")
    except Exception:
        pass

    return Document(path=path, kind="pdf", pages=pages, metadata=metadata, xmp=xmp, links=links)


# pdfTeX with OT1 fonts draws accents as separate glyphs, so text extraction gives "Sch¨olkopf" and "Franc ¸ois".
_SPACING_TO_COMBINING = {
    "\u00a8": "\u0308",  # diaeresis
    "\u00b4": "\u0301",  # acute
    "\u02c6": "\u0302",  # circumflex
    "\u02dc": "\u0303",  # tilde
    "\u02c7": "\u030c",  # caron
    "\u02da": "\u030a",  # ring
    "\u02dd": "\u030b",  # double acute
    "\u00b8": "\u0327",  # cedilla (follows its letter)
}
_ACCENT_BEFORE_RE = re.compile("([\u00a8\u00b4\u02c6\u02dc\u02c7\u02da\u02dd])\\s?([A-Za-z\u0131])")
_CEDILLA_AFTER_RE = re.compile("([cCsStT])\\s?\u00b8")


def fix_accents(text: str) -> str:
    """Join stray accent glyphs to their letter: "Sch¨olkopf" -> "Schölkopf", "Franc ¸ois" -> "François"."""
    if not any(ch in text for ch in "\u00a8\u00b4\u02c6\u02dc\u02c7\u02da\u02dd\u00b8"):
        return text

    def join(acc: str, letter: str) -> str:
        return unicodedata.normalize("NFC", letter.replace("\u0131", "i") + _SPACING_TO_COMBINING[acc])

    text = _CEDILLA_AFTER_RE.sub(lambda m: join("\u00b8", m.group(1)), text)
    text = _ACCENT_BEFORE_RE.sub(lambda m: join(m.group(1), m.group(2)), text)
    return text


def _page_uris(page) -> list[str]:
    uris = []
    try:
        annots = page.get("/Annots") or []
        for ref in annots:
            annot = ref.get_object()
            action = annot.get("/A")
            if action is None:
                continue
            action = action.get_object()
            uri = action.get("/URI")
            if uri:
                uris.append(str(uri))
    except Exception:
        pass
    return uris


# ------------------------------------------------------------------------- LaTeX

_INPUT_RE = re.compile(r"\\(?:input|include|subfile)\s*\{([^}]+)\}")


def strip_tex_comments(src: str) -> str:
    """Remove % comments but keep line structure, so line numbers stay correct."""
    out = []
    for line in src.split("\n"):
        out.append(re.sub(r"(?<!\\)%.*$", "", line))
    return "\n".join(out)


def find_main_tex(directory: Path) -> Path:
    candidates = sorted(directory.rglob("*.tex"))
    if not candidates:
        raise LoadError(f"{directory}: no .tex files found")
    sources = {c: strip_tex_comments(_read(c)) for c in candidates}
    with_docclass = [c for c in candidates if r"\documentclass" in sources[c]]
    for preferred in ("main.tex", "paper.tex"):
        for c in with_docclass:
            if c.name == preferred:
                return c
    if with_docclass:
        # A thesis may keep stand-alone test files in chapter folders; the real main file has \begin{document},
        # sits highest in the tree and pulls in the most other files.
        def score(c: Path) -> tuple:
            src = sources[c]
            return (r"\begin{document}" not in src, len(c.relative_to(directory).parts), -len(_INPUT_RE.findall(src)))

        return min(with_docclass, key=score)
    return candidates[0]


def load_tex(path: Path) -> Document:
    if path.is_dir():
        root_dir = path
        main = find_main_tex(path)
    else:
        root_dir = path.parent
        main = path

    files: dict[str, str] = {}

    def visit(f: Path) -> None:
        try:
            rel = str(f.relative_to(root_dir))
        except ValueError:
            rel = str(f)
        if rel in files or not f.is_file():
            return
        src = strip_tex_comments(_read(f))
        files[rel] = src
        for m in _INPUT_RE.finditer(src):
            name = m.group(1).strip()
            for cand in (root_dir / name, root_dir / f"{name}.tex", f.parent / name, f.parent / f"{name}.tex"):
                if cand.is_file():
                    visit(cand)
                    break

    visit(main)
    return Document(path=path, kind="tex", tex_files=files)


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8", errors="replace")


# --------------------------------------------------------------------------- zip

MAX_ZIP_BYTES = 300 * 1024 * 1024
MAX_ZIP_FILES = 5000


def unpack_zip(data: bytes, dest: Path) -> Path:
    """Unpack a zipped LaTeX project safely (no absolute paths, no '..', bounded size) and return its root.

    Raises ValueError with a message meant for the user.
    """
    import io
    import zipfile

    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise ValueError("That .zip file could not be opened.") from e
    infos = [i for i in zf.infolist() if not i.is_dir()]
    if len(infos) > MAX_ZIP_FILES or sum(i.file_size for i in infos) > MAX_ZIP_BYTES:
        raise ValueError("That .zip file is too large to check here; use the command line instead.")
    root = dest / "project"
    for info in infos:
        name = Path(info.filename)
        if name.is_absolute() or ".." in name.parts or name.parts[:1] == ("__MACOSX",):
            continue
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(zf.read(info))
    if not root.is_dir() or not any(root.rglob("*.tex")):
        raise ValueError("No .tex files in that .zip file.")
    # A zip of a folder has one top-level directory; check the folder itself.
    entries = list(root.iterdir())
    return entries[0] if len(entries) == 1 and entries[0].is_dir() else root
