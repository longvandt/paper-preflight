import io
import json
import subprocess
import threading
import zipfile
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import pytest

from blindlint import sources
from blindlint.cli import main
from blindlint.loaders import LoadError
from blindlint.sources import GitSource, HttpSource, git_command, is_remote, parse_remote

LEAKY_TEX = "\\documentclass{article}\n\\begin{document}\nContact: jane@uni.edu\n\\end{document}\n"


@pytest.mark.parametrize(
    "url, expected",
    [
        ("https://github.com/me/paper", GitSource("https://github.com/me/paper.git")),
        ("https://github.com/me/paper.git", GitSource("https://github.com/me/paper.git")),
        ("https://github.com/me/paper/tree/main/tex", GitSource("https://github.com/me/paper.git", "main", "tex")),
        ("https://github.com/me/paper/blob/dev/out/p.pdf", GitSource("https://github.com/me/paper.git", "dev", "out/p.pdf")),
        ("https://gitlab.com/g/paper/-/tree/main/src", GitSource("https://gitlab.com/g/paper.git", "main", "src")),
        ("https://bitbucket.org/t/paper/src/main/tex/", GitSource("https://bitbucket.org/t/paper.git", "main", "tex")),
        (
            "https://www.overleaf.com/project/0123456789abcdef01234567",
            GitSource("https://git.overleaf.com/0123456789abcdef01234567", overleaf=True),
        ),
        (
            "https://git.overleaf.com/0123456789abcdef01234567",
            GitSource("https://git.overleaf.com/0123456789abcdef01234567", overleaf=True),
        ),
        (
            "https://latex.example.edu/git/0123456789abcdef01234567",
            GitSource("https://latex.example.edu/git/0123456789abcdef01234567", overleaf=True),
        ),
        ("https://example.org/files/paper.pdf", HttpSource("https://example.org/files/paper.pdf", ".pdf")),
        (
            "https://raw.githubusercontent.com/me/p/main/x.zip",
            HttpSource("https://raw.githubusercontent.com/me/p/main/x.zip", ".zip"),
        ),
        ("git@github.com:me/paper.git", GitSource("git@github.com:me/paper.git")),
        ("https://git.example.org/me/paper", GitSource("https://git.example.org/me/paper")),
    ],
)
def test_parse_remote(url, expected):
    assert is_remote(url)
    assert parse_remote(url) == expected


def test_local_paths_are_not_remote():
    for p in ["paper/", "main.tex", "C:\\papers\\x.pdf", "./a:b.tex"]:
        assert not is_remote(p)


@pytest.mark.parametrize("url", ["https://www.overleaf.com/read/abcdefghijkl", "https://www.overleaf.com/9876543210qwertyzxcv"])
def test_overleaf_share_links_explain_what_to_do(url):
    with pytest.raises(LoadError, match="Git link"):
        parse_remote(url)


def test_overleaf_token_goes_in_env_not_argv(monkeypatch, tmp_path):
    monkeypatch.setenv("OVERLEAF_TOKEN", "olp_secret")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "2")  # keep git settings the user already passes this way
    cmd, env = git_command(GitSource("https://git.overleaf.com/0123456789abcdef01234567", overleaf=True), tmp_path / "r")
    assert not any("olp_secret" in c for c in cmd)
    assert env["GIT_CONFIG_COUNT"] == "4"
    assert [env["GIT_CONFIG_KEY_2"], env["GIT_CONFIG_VALUE_2"], env["GIT_CONFIG_KEY_3"]] == [
        "credential.helper",
        "",
        "credential.helper",
    ]
    assert "olp_secret" not in env["GIT_CONFIG_VALUE_3"] and env["BLINDLINT_GIT_TOKEN"] == "olp_secret"
    # The token is only sent to Overleaf.
    _, env = git_command(GitSource("https://github.com/me/p.git"), tmp_path / "r")
    assert env["GIT_CONFIG_COUNT"] == "2" and "BLINDLINT_GIT_TOKEN" not in env


def _git_repo(path):
    path.mkdir(parents=True)
    (path / "paper").mkdir()
    (path / "paper" / "main.tex").write_text(LEAKY_TEX)
    (path / "blindlint.toml").write_text('ignore = ["ANON003"]\nidentity = ["uni.edu"]\n')
    git = ["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@example.org"]
    subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "init"], check=True)
    return path


def test_check_git_repository(tmp_path, monkeypatch, capsys):
    repo = _git_repo(tmp_path / "origin")
    url = "https://github.com/me/paper/tree/main/paper"
    real = sources.parse_remote
    monkeypatch.setattr(sources, "parse_remote", lambda s: GitSource(f"file://{repo}", "main", real(s).subpath))
    monkeypatch.chdir(tmp_path)
    assert main(["check", url, "--format", "json"]) == 1
    out = json.loads(capsys.readouterr().out)
    findings = out["files"][url]
    assert any(f["rule"] == "ANON005" and f["file"] == "main.tex" and f["line"] == 3 for f in findings)
    assert any(f["rule"] == "ANON007" for f in findings)  # identity from the repository's own blindlint.toml


def test_git_failure_is_a_load_error(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sources, "parse_remote", lambda s: GitSource(f"file://{tmp_path}/missing"))
    assert main(["check", "https://github.com/me/nothing"]) == 2
    assert "git clone failed" in capsys.readouterr().err


def test_subfolder_missing_from_repository(tmp_path, monkeypatch, capsys):
    repo = _git_repo(tmp_path / "origin")
    monkeypatch.setattr(sources, "parse_remote", lambda s: GitSource(f"file://{repo}", "main", "nope"))
    assert main(["check", "https://github.com/me/paper/tree/main/nope"]) == 2
    assert "nope is not in the repository" in capsys.readouterr().err


def _zip_bytes():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("proj/main.tex", LEAKY_TEX)
    return buf.getvalue()


def test_check_local_zip(tmp_path, monkeypatch, capsys):
    z = tmp_path / "project.zip"
    z.write_bytes(_zip_bytes())
    monkeypatch.chdir(tmp_path)
    assert main(["check", str(z), "--format", "json"]) == 1
    findings = json.loads(capsys.readouterr().out)["files"][str(z)]
    assert any(f["rule"] == "ANON005" and f["file"] == "main.tex" for f in findings)


def test_default_path_is_current_folder(tex, monkeypatch, capsys):
    root = tex({"main.tex": LEAKY_TEX})
    monkeypatch.chdir(root)
    assert main(["check"]) == 1
    assert "ANON005" in capsys.readouterr().out


@pytest.fixture
def http_dir(tmp_path, monkeypatch):
    site = tmp_path / "site"
    site.mkdir()
    for var in ("http_proxy", "HTTP_PROXY", "https_proxy", "HTTPS_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.delenv(var, raising=False)
    handler = partial(SimpleHTTPRequestHandler, directory=str(site))
    handler.log_message = lambda *a: None
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield site, f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


def test_check_pdf_and_zip_from_url(http_dir, pdf, monkeypatch, capsys, tmp_path):
    site, base = http_dir
    (site / "paper.pdf").write_bytes(pdf([["Contact me at jane@uni.edu"]]).read_bytes())
    (site / "src.zip").write_bytes(_zip_bytes())
    monkeypatch.chdir(tmp_path)
    url = f"{base}/paper.pdf"
    assert main(["check", url, f"{base}/src.zip", "--format", "json"]) == 1
    files = json.loads(capsys.readouterr().out)["files"]
    assert any(f["rule"] == "ANON005" and f["file"] == url for f in files[url])
    assert any(f["rule"] == "ANON005" for f in files[f"{base}/src.zip"])
    assert main(["check", f"{base}/missing.pdf"]) == 2
    assert "download failed" in capsys.readouterr().err
