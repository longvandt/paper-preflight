import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from urllib.parse import quote

import pytest

from blindlint.ui import Handler


@pytest.fixture
def server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


def post(base, data, filename, options, origin=None):
    headers = {"X-Filename": quote(filename), "X-Options": quote(json.dumps(options))}
    if origin:
        headers["Origin"] = origin
    req = urllib.request.Request(base + "/api/check", data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_page_and_venues(server):
    with urllib.request.urlopen(server + "/") as r:
        assert b"Drop your paper here" in r.read()
    with urllib.request.urlopen(server + "/api/venues") as r:
        assert any(v["key"] == "iclr" for v in json.loads(r.read()))


def test_check_pdf(server, pdf):
    p = pdf([["Contact jane@uni.edu"], ["References"]], author="Jane Doe")
    status, data = post(server, p.read_bytes(), "my paper.pdf", {"venue": "iclr2027", "identity": ["Jane"]})
    assert status == 200 and data["file"] == "my paper.pdf" and data["venue"] == "ICLR (9 pages, 2027 rules)"
    rules = {f["rule"] for f in data["findings"]}
    assert {"ANON001", "ANON005", "ANON007", "PAGE001"} <= rules


def test_rejects_bad_input_and_cross_origin(server, pdf):
    assert post(server, b"hello", "notes.docx", {})[0] == 400
    assert post(server, b"not a pdf", "x.pdf", {})[0] == 400
    p = pdf([["x"]])
    assert post(server, p.read_bytes(), "x.pdf", {}, origin="https://evil.example")[0] == 403


def test_zip_project_gets_notation_checks_and_table(server):
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("paper/main.tex", "\\documentclass{article}\\begin{document}\n\\input{sec/method}\n\\end{document}\n")
        zf.writestr("paper/sec/method.tex", "Let $\\eta$ denote the learning rate.\n\n$\\mathbf{\\theta}$ here.\n")
        zf.writestr("../evil.tex", "outside")
    code, data = post(server, buf.getvalue(), "paper.zip", {})
    assert code == 200
    assert any(f["rule"] == "NOT008" and f["location"] == "sec/method.tex:3" for f in data["findings"])
    assert data["notation"]["rows"][0]["symbol"] == "\\eta"
    assert "learning rate" in data["notation"]["latex"]
    code, data = post(server, b"not a zip", "paper.zip", {})
    assert code == 400 and "zip" in data["error"]
