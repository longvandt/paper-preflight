"""Turn what the user typed into a local path: a file, a folder, a .zip, a Git repository or an Overleaf project.

    blindlint check paper/                                     # local folder (unchanged)
    blindlint check paper.zip                                  # zipped LaTeX project, e.g. Overleaf "Download > Source"
    blindlint check https://github.com/me/paper                # any Git repository (your usual Git sign-in is used)
    blindlint check https://github.com/me/paper/tree/main/tex  # one folder of it, on a branch
    blindlint check https://www.overleaf.com/project/<id>      # Overleaf Git integration, token in OVERLEAF_TOKEN
    blindlint check https://example.org/paper.pdf              # a PDF or .zip on the web

Remote sources are copied into a temporary folder that is deleted after the check. Nothing is uploaded.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import urllib.parse
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from .loaders import LoadError, unpack_zip

OVERLEAF_TOKEN_VARS = ("OVERLEAF_TOKEN", "BLINDLINT_OVERLEAF_TOKEN")
MAX_DOWNLOAD_BYTES = 300 * 1024 * 1024
_OVERLEAF_ID = r"[0-9a-f]{24}"
_FORGES = ("github.com", "gitlab.com", "bitbucket.org", "codeberg.org")


@dataclass(frozen=True)
class GitSource:
    url: str  # what `git clone` gets
    ref: str | None = None  # branch or tag
    subpath: str = ""  # folder or file inside the repository
    overleaf: bool = False


@dataclass(frozen=True)
class HttpSource:
    url: str
    suffix: str  # ".pdf", ".zip" or ".tex"


def is_remote(spec: str) -> bool:
    return bool(re.match(r"^(https?|ssh|git)://", spec)) or bool(re.match(r"^[\w.-]+@[\w.-]+:", spec))


def parse_remote(spec: str) -> GitSource | HttpSource:
    """Work out how to fetch a URL. Raises LoadError for links that cannot work, with what to do instead."""
    if not re.match(r"^https?://", spec):
        return GitSource(spec)  # ssh://, git://, git@host:path

    u = urllib.parse.urlsplit(spec)
    host = (u.hostname or "").lower()
    path = u.path.rstrip("/")
    parts = [urllib.parse.unquote(p) for p in path.split("/") if p]

    if host.endswith("overleaf.com"):
        if parts[:1] == ["read"] or (parts and re.fullmatch(r"\d{6,}[a-z]+", parts[0])):
            raise LoadError(
                f"{spec}: Overleaf share links only open in a browser, so they cannot be fetched from the command line. "
                "Use the project's Git link (Menu > Git, then set OVERLEAF_TOKEN), download the source "
                "(Menu > Download > Source) and run `blindlint check project.zip`, or use the bookmarklet in "
                "docs/INTEGRATIONS.md to check the project from the Overleaf page."
            )
        m = re.search(_OVERLEAF_ID, path)
        if not m:
            raise LoadError(f"{spec}: expected an Overleaf project link such as https://www.overleaf.com/project/<id>")
        return GitSource(f"https://git.overleaf.com/{m.group(0)}", overleaf=True)

    suffix = Path(path).suffix.lower()
    if host in _FORGES and len(parts) >= 2:
        owner, repo = parts[0], parts[1].removesuffix(".git")
        base = f"https://{host}/{owner}/{repo}.git"
        rest = parts[2:]
        if rest[:1] == ["-"]:  # GitLab: /owner/repo/-/tree/main/dir
            rest = rest[1:]
        if host == "bitbucket.org" and rest[:1] == ["src"] and len(rest) >= 2:
            return GitSource(base, ref=rest[1], subpath="/".join(rest[2:]))
        if rest[:1] in (["tree"], ["blob"]) and len(rest) >= 2:
            # The branch name may contain slashes; we take the first segment, which covers the usual main/master.
            return GitSource(base, ref=rest[1], subpath="/".join(rest[2:]))
        if not rest:
            return GitSource(base)
        if rest[:1] == ["raw"] or host == "raw.githubusercontent.com":
            pass  # fall through to a plain download
        else:
            raise LoadError(f"{spec}: expected a repository, folder or file link on {host}")
    if suffix in (".pdf", ".zip", ".tex"):
        return HttpSource(spec, suffix)
    # Any other https URL: self-hosted GitLab, Gitea, Overleaf Server Pro (/git/<id>), ... let git try.
    return GitSource(spec, overleaf=bool(re.search(rf"/git/{_OVERLEAF_ID}$", path)))


@contextmanager
def materialize(spec: str):
    """Yield a local path for `spec`. Local paths pass through; .zip files and URLs go to a temporary folder."""
    if not is_remote(spec):
        p = Path(spec)
        if p.suffix.lower() == ".zip" and p.is_file():
            with tempfile.TemporaryDirectory(prefix="blindlint-") as tmp:
                yield _unzip(p.read_bytes(), Path(tmp), spec)
        else:
            yield p
        return

    src = parse_remote(spec)
    with tempfile.TemporaryDirectory(prefix="blindlint-") as tmp:
        tmp_path = Path(tmp)
        if isinstance(src, HttpSource):
            data = _download(src.url)
            if src.suffix == ".zip":
                yield _unzip(data, tmp_path, spec)
            else:
                f = tmp_path / f"download{src.suffix}"
                f.write_bytes(data)
                yield f
            return
        repo = tmp_path / "repo"
        _clone(src, repo)
        target = repo / src.subpath if src.subpath else repo
        if not target.exists():
            raise LoadError(f"{spec}: {src.subpath} is not in the repository")
        yield target


def _unzip(data: bytes, dest: Path, label: str) -> Path:
    try:
        return unpack_zip(data, dest)
    except ValueError as e:
        raise LoadError(f"{label}: {e}") from e


def _download(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "blindlint"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            data = r.read(MAX_DOWNLOAD_BYTES + 1)
    except OSError as e:
        raise LoadError(f"{url}: download failed ({e})") from e
    if len(data) > MAX_DOWNLOAD_BYTES:
        raise LoadError(f"{url}: larger than {MAX_DOWNLOAD_BYTES // 2**20} MB")
    return data


def overleaf_token() -> str | None:
    for var in OVERLEAF_TOKEN_VARS:
        if os.environ.get(var):
            return os.environ[var].strip()
    return None


def git_command(src: GitSource, dest: Path) -> tuple[list[str], dict[str, str]]:
    """The clone command and the environment for it. Kept separate so tests can check it without a network."""
    cmd = ["git", "clone", "--quiet", "--depth", "1"]
    if src.ref:
        cmd += ["--branch", src.ref]
    cmd += [src.url, str(dest)]
    env = dict(os.environ)
    if not _interactive():
        env["GIT_TERMINAL_PROMPT"] = "0"  # fail instead of waiting for a password nobody can type
    token = overleaf_token() if src.overleaf else None
    if token:
        # Overleaf takes the user name "git" and the token as password. Hand them to git through a one-off
        # credential helper that reads the token from the environment, so it shows up neither in the process list
        # nor in the clone's .git/config. The empty helper first stops a stale stored password from being tried.
        env["BLINDLINT_GIT_TOKEN"] = token
        helper = '!f() { test "$1" = get && echo username=git && echo "password=$BLINDLINT_GIT_TOKEN"; }; f'
        n = int(env.get("GIT_CONFIG_COUNT", "0") or 0)
        for i, value in enumerate(("", helper)):
            env[f"GIT_CONFIG_KEY_{n + i}"] = "credential.helper"
            env[f"GIT_CONFIG_VALUE_{n + i}"] = value
        env["GIT_CONFIG_COUNT"] = str(n + 2)
    return cmd, env


def _interactive() -> bool:
    try:
        return os.isatty(0)
    except OSError:  # pragma: no cover
        return False


def _clone(src: GitSource, dest: Path) -> None:
    if shutil.which("git") is None:
        raise LoadError(f"{src.url}: git is not installed; install it or download the project and check the folder")
    cmd, env = git_command(src, dest)
    try:
        r = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=600)
    except subprocess.TimeoutExpired as e:
        raise LoadError(f"{src.url}: git clone took longer than 10 minutes") from e
    if r.returncode != 0:
        msg = (r.stderr or r.stdout).strip().splitlines()
        detail = msg[-1] if msg else f"exit status {r.returncode}"
        if src.overleaf and not overleaf_token():
            detail += (
                ". Overleaf asks for a Git token: create one in Overleaf under Account Settings > Git integration "
                "and set OVERLEAF_TOKEN=<token>. Git access needs a premium Overleaf plan on the project owner's side; "
                "on a free plan, download the source zip or use the bookmarklet (docs/INTEGRATIONS.md)"
            )
        elif src.overleaf:
            detail += ". Check that OVERLEAF_TOKEN is current and that the project owner's plan includes Git access"
        raise LoadError(f"{src.url}: git clone failed ({detail})")
