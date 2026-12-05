"""HTTP for the command line: a polite user agent, a per-source rate limit, retries on 429, and a disk cache.

The user agent names the tool and its homepage and nothing else. An email is only added if the user sets one
(`contact` in blindlint.toml or BLINDLINT_CONTACT), which is what Crossref asks for to join its faster pool.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from collections.abc import Callable
from pathlib import Path

from .. import __version__
from .sources import Request, Response

HOMEPAGE = "https://github.com/longvandt/blindlint"
CACHE_TTL = 30 * 24 * 3600  # a month: references do not change, but a fixed typo should show up eventually
MAX_RETRY_WAIT = 30.0

# fetch(url, headers, timeout) -> (status, headers, body); raises OSError on network failure
RawFetch = Callable[[str, dict, float], tuple[int, dict, str]]


def user_agent(contact: str | None = None) -> str:
    ua = f"blindlint/{__version__} (+{HOMEPAGE})"
    return f"{ua[:-1]}; mailto:{contact})" if contact else ua


def default_cache_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache")
    return Path(base) / "blindlint" / "http"


def urllib_fetch(url: str, headers: dict, timeout: float) -> tuple[int, dict, str]:
    import urllib.error
    import urllib.request

    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, dict(r.headers), r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode("utf-8", "replace")
        except Exception:
            pass
        return e.code, dict(e.headers or {}), body


class HttpClient:
    def __init__(
        self,
        contact: str | None = None,
        cache_dir: Path | None = None,
        fetch: RawFetch = urllib_fetch,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        timeout: float = 20.0,
        max_retries: int = 2,
    ):
        self.ua = user_agent(contact)
        self.cache_dir = cache_dir
        self.fetch_raw = fetch
        self.sleep = sleep
        self.clock = clock
        self.timeout = timeout
        self.max_retries = max_retries
        self._last: dict[str, float] = {}
        self.requests_sent = 0
        self.cache_hits = 0

    # -- cache
    def _cache_path(self, url: str) -> Path | None:
        if self.cache_dir is None:
            return None
        return self.cache_dir / (hashlib.sha256(url.encode()).hexdigest()[:32] + ".json")

    def _cache_get(self, url: str) -> Response | None:
        p = self._cache_path(url)
        if p is None or not p.is_file():
            return None
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if time.time() - data.get("time", 0) > CACHE_TTL or data.get("url") != url:
            return None
        return Response(data["status"], data["body"])

    def _cache_put(self, url: str, resp: Response) -> None:
        p = self._cache_path(url)
        if p is None:
            return
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_text(
                json.dumps({"url": url, "status": resp.status, "body": resp.body, "time": time.time()}), encoding="utf-8"
            )
            tmp.replace(p)
        except OSError:
            pass  # a read-only cache is not a reason to fail

    # -- rate limit
    def _wait(self, source: str, interval: float) -> None:
        last = self._last.get(source)
        if last is not None:
            delay = last + interval - self.clock()
            if delay > 0:
                self.sleep(delay)
        self._last[source] = self.clock()

    def get(self, req: Request) -> Response:
        cached = self._cache_get(req.url)
        if cached is not None:
            self.cache_hits += 1
            return cached
        headers = {"User-Agent": self.ua, "Accept": "application/json, application/atom+xml;q=0.9, */*;q=0.1", **req.headers}
        attempt = 0
        while True:
            self._wait(req.source, req.interval)
            self.requests_sent += 1
            try:
                status, rh, body = self.fetch_raw(req.url, headers, self.timeout)
            except (OSError, ValueError) as e:  # URLError, timeouts, TLS errors
                return Response(0, "", str(e))
            if status in (429, 500, 502, 503, 504) and attempt < self.max_retries:
                attempt += 1
                self.sleep(min(MAX_RETRY_WAIT, _retry_after(rh) or 2.0 * attempt))
                continue
            if status == 200 and _looks_like_html(body):  # bot walls answer 200/202 with an HTML page
                return Response(0, "", "the source answered with a web page instead of data")
            resp = Response(status, body)
            if status in (200, 404):
                self._cache_put(req.url, resp)
            return resp


def _retry_after(headers: dict) -> float | None:
    for k, v in headers.items():
        if k.lower() == "retry-after":
            try:
                return float(v)
            except ValueError:
                return None
    return None


def _looks_like_html(body: str) -> bool:
    head = body.lstrip()[:200].lower()
    return head.startswith("<!doctype html") or head.startswith("<html")
