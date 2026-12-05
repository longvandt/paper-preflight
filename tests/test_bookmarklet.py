import html
import shutil
import subprocess
import urllib.parse

import pytest

from blindlint.bookmarklet import FILE, READY, bookmarklet, bookmarklet_source
from blindlint.ui import render_page


def test_bookmarklet_targets_the_demo_origin_only():
    src = bookmarklet_source("https://example.org/pf/")
    assert "new URL(D).origin" in src and "'https://example.org/pf/'" in src
    assert "/download/zip" in src and "credentials: 'same-origin'" in src


def test_bookmarklet_url_decodes_to_the_source():
    url = bookmarklet("https://example.org/pf/")
    assert url.startswith("javascript:")
    assert not any(c in url for c in ' #"<>\n')
    decoded = urllib.parse.unquote(url[len("javascript:") :])
    assert "/project/" in decoded and FILE in decoded and READY in decoded


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_bookmarklet_is_valid_javascript(tmp_path):
    f = tmp_path / "bm.js"
    f.write_text(urllib.parse.unquote(bookmarklet()[len("javascript:") :]))
    subprocess.run(["node", "--check", str(f)], check=True)


def test_demo_page_offers_bookmarklet_and_listens():
    page = render_page("pyodide", "https://cdn.example/", "https://example.org/pf/")
    assert html.escape(bookmarklet("https://example.org/pf/"), quote=True) in page
    assert "e.source !== window.opener" in page and READY in page
    assert "Writing in Overleaf?" not in render_page("server")
