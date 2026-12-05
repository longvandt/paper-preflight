"""Build the static, in-browser demo (GitHub Pages).

    python -m blindlint.web site/

writes site/index.html and site/py.zip (this package plus pypdf, pure Python). The page loads Pyodide from a CDN
and runs the checks in the visitor's browser, so PDFs are never uploaded.
"""

from __future__ import annotations

import argparse
import shutil
import zipfile
from pathlib import Path

from .bookmarklet import DEMO_URL
from .ui import render_page

PYODIDE_VERSION = "314.0.7"
DEFAULT_PYODIDE_URL = f"https://cdn.jsdelivr.net/npm/pyodide@{PYODIDE_VERSION}/"


def _add_package(zf: zipfile.ZipFile, pkg_dir: Path) -> None:
    for f in sorted(pkg_dir.rglob("*")):
        if f.is_file() and "__pycache__" not in f.parts and f.suffix in (".py", ".typed", ".toml"):
            zf.write(f, f.relative_to(pkg_dir.parent).as_posix())


def build_site(out: Path, pyodide_url: str = DEFAULT_PYODIDE_URL, site_url: str = DEMO_URL) -> None:
    import pypdf

    import blindlint

    out.mkdir(parents=True, exist_ok=True)
    if not pyodide_url.endswith("/"):
        pyodide_url += "/"
    (out / "index.html").write_text(render_page("pyodide", pyodide_url, site_url), encoding="utf-8")
    with zipfile.ZipFile(out / "py.zip", "w", zipfile.ZIP_DEFLATED) as zf:
        _add_package(zf, Path(blindlint.__file__).parent)
        _add_package(zf, Path(pypdf.__file__).parent)
    (out / ".nojekyll").write_text("")
    sample = Path(blindlint.__file__).parents[2] / "examples" / "leaky-paper.pdf"
    if sample.is_file():  # present in a source checkout, not in an installed wheel
        shutil.copy(sample, out / "leaky-paper.pdf")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("out", type=Path)
    ap.add_argument("--pyodide-url", default=DEFAULT_PYODIDE_URL)
    ap.add_argument("--site-url", default=DEMO_URL, help="where the site is served; the Overleaf bookmarklet opens it")
    args = ap.parse_args(argv)
    build_site(args.out, args.pyodide_url, args.site_url)
    print(f"built {args.out}/index.html and {args.out}/py.zip")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
