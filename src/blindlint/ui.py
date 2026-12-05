"""A small local web UI: `blindlint ui` opens a page where you drop a PDF and see the findings.

The server only listens on 127.0.0.1 and uses the Python standard library. Files are written to a temporary
file for the duration of one check and deleted right after. Nothing is sent anywhere else, except reference
titles when the user ticks "check that every reference exists".
"""

from __future__ import annotations

import html
import json
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

from . import __version__
from .api import run_check, venues
from .bookmarklet import DEMO_URL, RECEIVER, bookmarklet
from .loaders import LoadError

MAX_UPLOAD = 200 * 1024 * 1024  # 200 MB


class Handler(BaseHTTPRequestHandler):
    server_version = f"blindlint/{__version__}"

    def log_message(self, fmt, *args):  # keep the terminal quiet
        pass

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            self._send(200, render_page("server").encode(), "text/html; charset=utf-8")
        elif self.path == "/api/venues":
            self._json(200, venues())
        else:
            self._send(404, b"not found", "text/plain")

    def do_POST(self):
        if self.path != "/api/check":
            return self._send(404, b"not found", "text/plain")
        # Only accept requests from our own page, so other websites cannot post to this server.
        host = self.headers.get("Host", "")
        origin = self.headers.get("Origin")
        if origin and origin not in (f"http://{host}",):
            return self._json(403, {"error": "cross-origin request refused"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0 or length > MAX_UPLOAD:
            return self._json(400, {"error": "empty or too large upload"})
        data = self.rfile.read(length)
        try:
            # Optional result files travel in front of the paper: X-Results-Length bytes of JSON, then the file.
            n = int(self.headers.get("X-Results-Length", "0") or 0)
            results = json.loads(data[:n]) if n else []
            data = data[n:]
            filename = unquote(self.headers.get("X-Filename", "paper.pdf"))
            options = json.loads(unquote(self.headers.get("X-Options", "{}")))
            options["results"] = results
            self._json(200, run_check(data, Path(filename).name, options))
        except (ValueError, KeyError, LoadError) as e:
            msg = e.args[0] if e.args else str(e)
            self._json(400, {"error": str(msg)})


def serve(port: int = 8765, open_browser: bool = True) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"blindlint UI running at {url}  (files stay on this computer; Ctrl+C to stop)")
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        server.server_close()


PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>blindlint · check your paper before you submit</title>
<meta name="description" content="Check a research paper for anonymity leaks, page and word limits, numbers, notation and references before you submit.">
<link rel="icon" href="data:image/svg+xml,{{FAVICON}}">
<style>
:root{--bg:#f6f6f3;--card:#fff;--fg:#111111;--muted:#64646b;--line:#e2e2de;--soft:#f0f0ec;--tint:#ececE8;--accent:#111111;--onaccent:#fff;--brand:#E63312;--mark:#fff;
--err:#c4314b;--errbg:#fdecef;--warn:#9a5a00;--warnbg:#fff3dc;--info:#2f55d4;--infobg:#ebf0fe;--ok:#1d7a46;--okbg:#e4f4ea;
--shadow:0 1px 2px rgba(0,0,0,.04),0 4px 16px rgba(0,0,0,.04)}
@media (prefers-color-scheme:dark){:root{--bg:#0d1117;--card:#161b22;--fg:#f2f2f2;--muted:#9a9fa8;--line:#2d333b;--soft:#1f252d;--tint:#262c35;
--accent:#f2f2f2;--onaccent:#0d1117;--brand:#FF4A2A;--mark:#0d1117;--err:#ff7b8d;--errbg:#3a1d23;--warn:#ffb54d;--warnbg:#382a14;--info:#86a4ff;--infobg:#1c2440;--ok:#5fd18f;--okbg:#16301f;
--shadow:none}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",sans-serif}
a{color:var(--fg);text-decoration-color:var(--brand);text-underline-offset:2px}
code{font-family:ui-monospace,Menlo,monospace;font-size:.88em;background:var(--soft);padding:1px 4px;border-radius:4px}
.wrap{max-width:1180px;margin:0 auto;padding:0 20px}

/* top bar */
.top{border-bottom:1px solid var(--line);background:var(--card)}
.top .wrap{display:flex;align-items:center;gap:12px;height:52px}
.brand{display:flex;align-items:center;gap:10px;font-weight:700;font-size:16px;letter-spacing:-.01em;color:var(--fg);text-decoration:none}
.brand svg{width:26px;height:26px;flex:none}
.top .spacer{flex:1}
.badge{display:inline-flex;align-items:center;gap:6px;font-size:13px;color:var(--ok);background:var(--okbg);padding:4px 10px;border-radius:999px;font-weight:600}
.top a.gh{font-size:14px;color:var(--muted);text-decoration:none}
.top a.gh:hover{color:var(--fg)}
@media (max-width:640px){.top .badge{display:none}}

/* hero: one line and a short subline */
.hero{padding:18px 0 14px}
.hero h1{font-size:24px;line-height:1.2;letter-spacing:-.015em;margin:0 0 4px}
.hero p{margin:0;color:var(--muted);font-size:15px}
@media (max-width:640px){.hero h1{font-size:21px}.hero p{font-size:14px}}

/* two columns: the form, and the checks it turns on */
.layout{display:grid;grid-template-columns:minmax(0,1fr) 360px;gap:20px;align-items:start}
@media (max-width:960px){.layout{grid-template-columns:1fr}}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:18px 20px;margin-bottom:14px;box-shadow:var(--shadow)}
#form{padding:6px 20px 16px}

.step{display:grid;grid-template-columns:26px 150px minmax(0,1fr);gap:0 14px;align-items:start;padding:14px 0}
.step+.step{border-top:1px solid var(--line)}
.num{width:26px;height:26px;border-radius:50%;display:grid;place-items:center;font-size:12px;font-weight:700;background:var(--soft);color:var(--muted);border:1px solid var(--line)}
.step.done .num{background:var(--accent);color:var(--onaccent);border-color:var(--accent)}
.st-head{padding-top:2px}
.st-head .ttl{display:flex;flex-wrap:wrap;align-items:center;gap:2px 6px}
.step h2{font-size:15px;line-height:1.3;margin:0}
.tagline{flex-basis:100%;order:3;font-size:12px;color:var(--muted)}
.tagline.req{color:var(--brand);font-weight:600}
.help{flex:none;width:20px;height:20px;padding:0;border-radius:50%;border:1px solid var(--line);background:var(--card);color:var(--muted);
font:700 12px/18px inherit;text-align:center;cursor:pointer}
.help:hover,.help:focus-visible,.help[aria-expanded="true"]{color:var(--onaccent);background:var(--accent);border-color:var(--accent)}
@media (max-width:640px){
  .step{grid-template-columns:26px minmax(0,1fr);padding:12px 0}
  .step .ctl{grid-column:2/-1;margin-top:8px}
  .tagline{flex-basis:auto;order:0}
  .help{width:26px;height:26px;line-height:24px;margin-left:auto}
}

#drop{display:flex;align-items:center;gap:12px;border:2px dashed var(--line);border-radius:12px;padding:14px 16px;cursor:pointer;transition:.15s;background:var(--card)}
#drop:hover,#drop:focus-visible,#drop.hover{border-color:var(--accent);background:var(--tint);outline:none}
#drop.has-file{border-style:solid;border-color:var(--ok);background:var(--okbg)}
#drop .ico{font-size:24px;line-height:1}
#drop .txt{flex:1;min-width:0}
#drop strong{display:block;font-size:15px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#drop .txt span{color:var(--muted);font-size:13px}
#drop .browse{font-size:13px;font-weight:600;padding:6px 12px;border-radius:8px;background:var(--accent);color:var(--onaccent);white-space:nowrap}
@media (max-width:640px){#drop .browse{display:none}}
.sample{margin:6px 0 0;font-size:13px;color:var(--muted)}

.row2{display:grid;grid-template-columns:minmax(0,1fr) 128px;gap:10px}
@media (max-width:640px){.row2{grid-template-columns:minmax(0,1fr) 108px}}
.row3{display:grid;grid-template-columns:1fr 1fr;gap:10px}
@media (max-width:640px){.row3{grid-template-columns:1fr}}
label{display:block;font-size:12px;font-weight:600;color:var(--muted);margin:0 0 4px}
select,input{width:100%;padding:8px 11px;border:1px solid var(--line);border-radius:9px;background:var(--card);color:var(--fg);font:inherit}
input:focus{outline:2px solid var(--accent);outline-offset:-1px;border-color:transparent}
input[type=file]{padding:6px;font-size:14px}
.toggle{display:flex;gap:10px;align-items:center;cursor:pointer;font-weight:600;font-size:14px;color:var(--fg);margin:3px 0 0}
.toggle input{width:auto;margin:0;accent-color:var(--accent);transform:scale(1.15)}
.toggle small{font-weight:400;color:var(--muted);font-size:13px}
.loc{font-size:12px;color:var(--muted)}

.combo{position:relative}
.combo input{padding-right:34px}
.combo .clear{position:absolute;right:4px;top:4px;margin:0;padding:4px 9px;background:none;color:var(--muted);font-size:18px;line-height:1;border:0;cursor:pointer}
.combo ul{position:absolute;z-index:10;left:0;right:0;top:100%;margin:4px 0 0;padding:4px;list-style:none;max-height:340px;overflow:auto;
background:var(--card);border:1px solid var(--line);border-radius:9px;box-shadow:0 8px 24px rgba(0,0,0,.14)}
.combo li{padding:6px 8px;border-radius:6px;cursor:pointer}
.combo li[aria-selected="true"]{background:var(--tint)}
.combo li.group{cursor:default;font-size:12px;font-weight:600;color:var(--muted);padding:8px 8px 2px}
.combo li .meta{display:block;font-size:12px;color:var(--muted)}
.combo li mark{background:none;color:var(--accent);font-weight:700}
.tag{font-size:11px;padding:1px 6px;border-radius:999px;margin-left:6px;vertical-align:1px}
#venueInfo:not(:empty){margin-top:5px}

.go{display:flex;align-items:center;gap:14px;flex-wrap:wrap;padding-top:14px;border-top:1px solid var(--line)}
button{padding:10px 18px;border:0;border-radius:9px;background:var(--accent);color:var(--onaccent);font:inherit;font-weight:600;cursor:pointer}
button:disabled{opacity:.45;cursor:default}
#run{padding:11px 24px;font-size:16px}
button.secondary{background:var(--tint);color:var(--accent)}
#status{font-size:14px;color:var(--muted)}

/* the checks overview: a fixed grid that never changes shape, details open in the drawer */
.side{position:sticky;top:14px}
@media (max-width:960px){.side{position:static}}
.guide .ghead{display:flex;align-items:baseline;justify-content:space-between;gap:10px}
.guide h3{font-size:16px;margin:0;letter-spacing:-.01em}
#tally{font-size:13px;color:var(--muted);white-space:nowrap}
.bar{height:6px;border-radius:999px;background:var(--soft);overflow:hidden;border:1px solid var(--line);margin:8px 0 12px}
.bar i{display:block;height:100%;width:0;background:var(--ok);border-radius:999px;transition:width .3s}
.tiles{list-style:none;margin:0 0 10px;padding:0;display:grid;grid-template-columns:1fr 1fr;gap:8px}
.tile{display:flex;gap:8px;align-items:flex-start;width:100%;height:100%;text-align:left;padding:9px 10px;border:1px solid var(--line);border-radius:10px;
background:var(--card);color:var(--fg);font-weight:400;font-size:13px;line-height:1.3}
.tile:hover,.tile:focus-visible,.tile[aria-expanded="true"]{border-color:var(--accent);background:var(--soft)}
.tile b{display:block;font-size:13.5px}
.tile small{display:block;font-size:12px;margin-top:1px}
.dot{flex:none;width:18px;height:18px;border-radius:50%;display:grid;place-items:center;font-size:11px;font-weight:800}
.dot.on{background:var(--okbg);color:var(--ok)}.dot.partial{background:var(--warnbg);color:var(--warn)}.dot.off{background:var(--soft);color:var(--muted);border:1px solid var(--line)}
small.on{color:var(--ok)}small.partial{color:var(--warn)}small.off{color:var(--muted)}
.guide .loc{margin:0}

/* "What's this?" drawer: slides in from the right on wide screens, up from the bottom on phones */
#scrim{position:fixed;inset:0;background:rgba(0,0,0,.28);z-index:40;opacity:0;pointer-events:none;transition:opacity .2s}
#drawer{position:fixed;z-index:50;top:0;right:0;bottom:0;width:min(400px,100vw);background:var(--card);border-left:1px solid var(--line);
box-shadow:-12px 0 32px rgba(0,0,0,.12);display:flex;flex-direction:column;transform:translateX(100%);visibility:hidden;
transition:transform .22s ease,visibility 0s .22s}
#drawer.open{transform:none;visibility:visible;transition:transform .22s ease}
@media (max-width:640px){
  #drawer{top:auto;left:0;width:auto;max-height:80vh;border-left:0;border-top:1px solid var(--line);border-radius:16px 16px 0 0;transform:translateY(100%)}
  #scrim.open{opacity:1;pointer-events:auto}
}
@media (prefers-reduced-motion:reduce){#drawer,#drawer.open,#scrim{transition:none}}
.dhead{display:flex;align-items:flex-start;gap:10px;padding:16px 20px 12px;border-bottom:1px solid var(--line)}
.dhead>div{flex:1}
.eyebrow{font-size:12px;font-weight:700;text-transform:uppercase;letter-spacing:.06em;color:var(--brand);margin:0 0 2px}
.dhead h3{font-size:18px;margin:0;letter-spacing:-.01em}
.x{background:none;color:var(--muted);font-size:24px;line-height:1;padding:2px 6px;margin:-2px -6px 0 0}
.x:hover{color:var(--fg)}
.dbody{padding:14px 20px 22px;overflow:auto;font-size:14px}
.dbody .lead{margin:0 0 4px;font-size:15px}
.dbody h4{font-size:12px;font-weight:700;text-transform:uppercase;letter-spacing:.05em;color:var(--muted);margin:16px 0 6px}
.dbody ul{margin:0;padding-left:18px}
.dbody li{margin:3px 0}
.dbody p{margin:0 0 8px}
.state{display:flex;gap:8px;align-items:flex-start;padding:10px 12px;border-radius:10px;margin:10px 0 0}
.state.on{background:var(--okbg)}.state.partial{background:var(--warnbg)}.state.off{background:var(--soft)}
.chips{display:flex;flex-wrap:wrap;gap:6px}
.chips button{padding:4px 10px;font-size:13px;font-weight:600;border-radius:999px;background:var(--soft);color:var(--fg);border:1px solid var(--line)}
.ex{font:13px/1.5 ui-monospace,Menlo,monospace;background:var(--soft);border:1px solid var(--line);border-radius:8px;padding:8px 10px;white-space:pre-wrap;word-break:break-word}
.note{font-size:13px;color:var(--muted)}

/* results */
#results{scroll-margin-top:16px}
.results-head{display:flex;align-items:baseline;gap:10px;margin:28px 0 10px}
.results-head h2{margin:0;font-size:20px}
.summary{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:12px}
.pill{padding:3px 10px;border-radius:999px;font-size:13px;font-weight:600}
.error{color:var(--err);background:var(--errbg)}.warning{color:var(--warn);background:var(--warnbg)}
.info{color:var(--info);background:var(--infobg)}.ok{color:var(--ok);background:var(--okbg)}
.f{border-top:1px solid var(--line);padding:12px 0}
.f:first-of-type{border-top:0}
.head{display:flex;gap:8px;align-items:baseline;flex-wrap:wrap}
.rule{font-family:ui-monospace,Menlo,monospace;font-size:12px;color:var(--muted)}
.msg{font-weight:600;word-break:break-word}
.snip{margin:6px 0 0;padding:6px 10px;border-left:3px solid var(--line);color:var(--muted);font-size:13px;word-break:break-word}
.hint{margin-top:6px;font-size:13px}
.err-box{color:var(--err)}
details.nt summary{cursor:pointer;font-weight:600}
.nt table{width:100%;border-collapse:collapse;margin-top:10px;font-size:13px}
.nt th,.nt td{text-align:left;padding:5px 8px;border-top:1px solid var(--line);vertical-align:top}
.nt th{color:var(--muted);font-weight:600}
.nt code{font-family:ui-monospace,Menlo,monospace;font-size:12px;background:none;padding:0}
.nt .none{color:var(--muted)}
.nt button{margin-top:10px;padding:6px 12px;font-size:13px}
.score .scorehead{display:flex;gap:18px;align-items:center}
.score .big{font-size:44px;font-weight:800;line-height:1;padding:10px 14px;border-radius:12px;font-variant-numeric:tabular-nums}
.score .big small{font-size:14px;font-weight:600;opacity:.8}
.score .verdict{display:inline-block;font-size:18px;font-weight:700;background:none}
.score ul{margin:6px 0 0;padding-left:18px}
.score .ded{list-style:none;padding-left:0}
.score .ded li{padding:3px 0 3px 45px;text-indent:-45px}
.score .minus{display:inline-block;min-width:40px;text-indent:0;font-weight:700;color:var(--err);font-variant-numeric:tabular-nums}
.score h3{font-size:15px;margin:18px 0 2px}
.score .cov{list-style:none;padding-left:0}
.score .cov li{padding:3px 0 3px 23px;text-indent:-23px}
.score .st{display:inline-block;width:18px;text-indent:0;text-align:center;font-weight:700;background:none}
.score .st.muted{color:var(--muted)}
.score .actions{display:flex;gap:8px;flex-wrap:wrap;margin:10px 0 6px}
.score .preview summary{cursor:pointer;color:var(--muted);font-size:13px}
.score pre{max-height:360px;overflow:auto;white-space:pre-wrap;word-break:break-word;background:var(--bg);border:1px solid var(--line);
border-radius:8px;padding:10px;font:12px/1.5 ui-monospace,Menlo,monospace}
footer{color:var(--muted);font-size:12px;text-align:center;padding:28px 0 40px}
.bm{display:inline-block;padding:6px 12px;border-radius:8px;background:var(--tint);border:1px dashed var(--accent);
text-decoration:none;font-weight:600;cursor:grab}
.overleaf{padding:14px 18px;font-size:14px}.overleaf p{margin:0}.bmrow{display:flex;align-items:center;gap:8px;margin-top:8px!important}
</style>
</head>
<body>
<header class="top"><div class="wrap">
  <a class="brand" href="./">{{LOGO}}<span>blindlint</span></a>
  <span class="spacer"></span>
  <span class="badge" title="{{PRIVACY_LONG}}">🔒 {{PRIVACY_SHORT}}</span>
  <a class="gh" href="https://github.com/longvandt/blindlint" target="_blank" rel="noopener">GitHub</a>
</div></header>

<main class="wrap">
  <section class="hero">
    <h1>Catch desk-reject problems before you submit.</h1>
    <p>{{SUBTITLE}}</p>
  </section>

  <div class="layout">
    <form class="card" id="form" onsubmit="return false" aria-label="Your paper and options">

      <section class="step" data-step="paper" id="step-paper">
        <div class="num">1</div>
        <div class="st-head"><div class="ttl"><h2 id="h-paper">Your paper</h2><span class="tagline req">Required</span>{{HELP:paper}}</div></div>
        <div class="ctl">
          <div id="drop" tabindex="0" role="button" aria-labelledby="h-paper dropTitle">
            <span class="ico" aria-hidden="true">📄</span>
            <span class="txt"><strong id="dropTitle">Drop your paper here</strong><span id="dropSub">PDF, LaTeX .zip, .tex or .bib</span></span>
            <span class="browse" aria-hidden="true">Choose file</span>
            <input id="file" type="file" accept=".pdf,.tex,.zip,.bib" hidden>
          </div>
          {{SAMPLE}}
        </div>
      </section>

      <section class="step" data-step="venue" id="step-venue">
        <div class="num">2</div>
        <div class="st-head"><div class="ttl"><h2 id="h-venue">Venue</h2><span class="tagline">Recommended</span>{{HELP:venue}}</div></div>
        <div class="ctl">
          <div class="row2">
            <div class="combo">
              <input id="venue" role="combobox" aria-autocomplete="list" aria-expanded="false" aria-controls="venueList" aria-labelledby="h-venue"
                autocomplete="off" spellcheck="false" placeholder="Search: iclr, acl, robotics…">
              <button type="button" class="clear" id="venueClear" aria-label="Clear venue" hidden>×</button>
              <ul id="venueList" role="listbox" aria-label="Venues" hidden></ul>
            </div>
            <input id="maxPages" type="number" min="1" inputmode="numeric" placeholder="or page limit" aria-label="Or your own page limit">
          </div>
          <div id="venueInfo" class="loc"></div>
        </div>
      </section>

      <section class="step" data-step="you" id="step-you">
        <div class="num">3</div>
        <div class="st-head"><div class="ttl"><h2>About you</h2><span class="tagline">Optional</span>{{HELP:you}}</div></div>
        <div class="ctl row3">
          <div><label for="identity">Your names</label>
            <input id="identity" placeholder="Jane Doe, Example Univ."></div>
          <div><label for="allow">Links to ignore</label>
            <input id="allow" placeholder="github.com/pytorch/"></div>
        </div>
      </section>

      <section class="step" data-step="results" id="step-results">
        <div class="num">4</div>
        <div class="st-head"><div class="ttl"><h2 id="h-results">Result files</h2><span class="tagline">Optional</span>{{HELP:results}}</div></div>
        <div class="ctl"><input id="resultFiles" type="file" multiple aria-labelledby="h-results"></div>
      </section>

      <section class="step" data-step="online" id="step-online">
        <div class="num">5</div>
        <div class="st-head"><div class="ttl"><h2>References</h2><span class="tagline">Optional</span>{{HELP:online}}</div></div>
        <div class="ctl"><label class="toggle"><input id="online" type="checkbox">
          <span>Check my references online <small>· only the reference list is sent</small></span></label></div>
      </section>

      <div class="go">
        <button id="run" type="button" disabled>Check my paper</button>
        <div id="status" role="status">Add your paper to start.</div>
      </div>
    </form>

    <div class="side">
      <section class="card guide" id="guide" aria-labelledby="guideTitle">
        <div class="ghead"><h3 id="guideTitle">9 checks, one report</h3><span id="tally"></span></div>
        <div class="bar" aria-hidden="true"><i id="tallyBar"></i></div>
        <ul class="tiles" id="tiles"></ul>
        <p class="loc">Click a check to see what it looks for.</p>
      </section>
{{EXTRA}}
    </div>
  </div>

  <div id="results" tabindex="-1"></div>
  <footer>{{FOOTER}}</footer>
</main>

<div id="scrim"></div>
<aside id="drawer" role="dialog" aria-labelledby="drawerTitle" tabindex="-1">
  <div class="dhead"><div><p class="eyebrow" id="drawerEyebrow"></p><h3 id="drawerTitle"></h3></div>
    <button type="button" class="x" id="drawerClose" aria-label="Close">×</button></div>
  <div class="dbody" id="drawerBody"></div>
</aside>
{{BACKEND}}
<script>
const $ = s => document.querySelector(s);
const store = {get(k){try{return localStorage.getItem(k)}catch(e){return null}}, set(k,v){try{localStorage.setItem(k,v)}catch(e){}}};
let file = null, scrollToResults = false;

// Venue picker: a search box with a list underneath. Type part of a name, alias, full name or field.
let venues = [], venueKey = '', active = -1, shown = [];
const FIELD_NAMES = {ml: 'Machine learning', nlp: 'Natural language processing', cv: 'Computer vision', ai: 'Artificial intelligence',
  robotics: 'Robotics', speech: 'Speech and signal processing', 'data-mining': 'Data mining', ir: 'Information retrieval and the web',
  databases: 'Databases', systems: 'Systems', networking: 'Networking', security: 'Security and privacy', se: 'Software engineering',
  hci: 'Human-computer interaction', graphics: 'Graphics', theory: 'Theory', medical: 'Medical imaging'};
const norm = s => s.toLowerCase().trim().replace(/[\s_]+/g, '-').replace(/-?(19|20)\d\d(?=$|-)/g, '').replace(/^-+|-+$/g, '');

function similar(a, b) {  // share of characters in common order, like difflib's ratio
  const m = Array(b.length + 1).fill(0);
  for (const ca of a) { let prev = 0; for (let j = 1; j <= b.length; j++) { const t = m[j]; m[j] = ca === b[j - 1] ? prev + 1 : Math.max(m[j], m[j - 1]); prev = t; } }
  return 2 * m[b.length] / (a.length + b.length || 1);
}
function searchVenues(query) {
  const q = norm(query);
  if (!q) return venues.slice();
  const terms = q.split('-').filter(Boolean), phrase = terms.join(' ');
  const out = [];
  for (const v of venues) {
    const names = [v.key, ...v.aliases], words = [...names, v.name.toLowerCase(), v.full_name.toLowerCase()].join(' ');
    const hay = words + ' ' + v.fields.join(' ') + ' ' + v.fields.map(f => (FIELD_NAMES[f] || '').toLowerCase()).join(' ');
    let score = 0;
    if (names.includes(q)) score = 100;
    else if (names.some(n => n.startsWith(q)) || v.name.toLowerCase().startsWith(phrase)) score = 80;
    else if (words.includes(phrase)) score = 70;
    else if (terms.every(t => hay.includes(t))) score = terms.some(t => words.includes(t)) ? 60 : 40;
    else { const c = Math.max(...[...names, v.name.toLowerCase()].map(n => similar(q, n))); if (c >= 0.75) score = c * 30; }
    if (score) out.push([score, v]);
  }
  return out.sort((a, b) => b[0] - a[0] || a[1].name.localeCompare(b[1].name)).map(x => x[1]);
}
function highlight(text, query) {
  const t = esc(text), terms = norm(query).split('-').filter(x => x.length > 1);
  if (!terms.length) return t;
  return t.replace(new RegExp('(' + terms.map(x => x.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|') + ')', 'gi'), '<mark>$1</mark>');
}
function venueRow(v, i, q) {
  const tags = (v.verified ? '' : '<span class="tag warning">unverified</span>') + (v.review === 'double-blind' ? '' : `<span class="tag info">${esc(v.review)}</span>`);
  return `<li role="option" id="vopt${i}" data-i="${i}" aria-selected="${i === active}">${highlight(v.label, q)}${tags}
    <span class="meta">${highlight(v.full_name, q)}${v.aliases.length ? ' · also ' + highlight(v.aliases.join(', '), q) : ''}</span></li>`;
}
function renderList() {
  const q = $('#venue').value, list = $('#venueList');
  shown = searchVenues(q);
  let html = '', i = 0, lastGroup = null;
  if (!q.trim()) html += `<li class="group">${venues.length} venues · type to filter</li>`;
  for (const v of shown) {
    const group = q.trim() ? null : (FIELD_NAMES[v.fields[0]] || v.fields[0]);
    if (group !== lastGroup && group) html += `<li class="group">${esc(group)}</li>`;
    lastGroup = group; html += venueRow(v, i++, q);
  }
  if (!shown.length) html = `<li class="group">No venue matches “${esc(q)}”. Use a custom page limit instead.</li>`;
  list.innerHTML = html;
}
function sortForBrowsing() {
  const order = Object.keys(FIELD_NAMES);
  venues.sort((a, b) => order.indexOf(a.fields[0]) - order.indexOf(b.fields[0]) || a.name.localeCompare(b.name));
}
function openList() { active = -1; renderList(); $('#venueList').hidden = false; $('#venue').setAttribute('aria-expanded', 'true'); }
function closeList() { $('#venueList').hidden = true; $('#venue').setAttribute('aria-expanded', 'false'); $('#venue').removeAttribute('aria-activedescendant'); }
function setActive(i) {
  active = Math.max(-1, Math.min(i, shown.length - 1));
  for (const li of $('#venueList').querySelectorAll('li[role=option]')) li.setAttribute('aria-selected', String(+li.dataset.i === active));
  const el = document.getElementById('vopt' + active);
  if (el) { el.scrollIntoView({block: 'nearest'}); $('#venue').setAttribute('aria-activedescendant', el.id); }
}
function chooseVenue(v) {
  const changed = (v ? v.key : '') !== venueKey;
  venueKey = v ? v.key : '';
  $('#venue').value = v ? v.label : '';
  $('#venueClear').hidden = !v;
  closeList();
  showVenueInfo(v);
  store.set('pf.venue', venueKey);
  if (changed && file) check();
}
function showVenueInfo(v) {
  const box = $('#venueInfo');
  if (!v) { box.innerHTML = ''; return; }
  const review = v.review === 'single-blind' ? 'Names allowed (single-blind)' : v.review === 'double-blind' ? 'Anonymous review' : esc(v.review);
  const call = `<a href="${esc(v.source)}" target="_blank" rel="noopener">official call</a>`;
  box.innerHTML = `${review} · ${v.verified ? `rules from the ${call}, checked ${esc(v.checked)}${v.archive ? ' (from an archived copy)' : ''}` : `<strong>unverified</strong>, check the ${call}`}`;
  if (v.notes) box.title = v.notes; else box.removeAttribute('title');
}
const venueInput = $('#venue');
venueInput.addEventListener('focus', () => { venueInput.select(); openList(); });
venueInput.addEventListener('input', () => { venueKey = ''; $('#venueClear').hidden = !venueInput.value; openList(); if (shown.length) setActive(0); });
venueInput.addEventListener('keydown', e => {
  const open = !$('#venueList').hidden;
  if (e.key === 'ArrowDown') { e.preventDefault(); if (!open) openList(); setActive(active + 1); }
  else if (e.key === 'ArrowUp') { e.preventDefault(); setActive(active - 1); }
  else if (e.key === 'Enter' && open) { e.preventDefault(); if (shown[active]) chooseVenue(shown[active]); else if (shown.length === 1) chooseVenue(shown[0]); }
  else if (e.key === 'Escape') { closeList(); }
});
venueInput.addEventListener('blur', () => setTimeout(() => {
  closeList();
  const v = venues.find(x => x.key === venueKey);
  if (v) venueInput.value = v.label;
  else if (venueInput.value.trim()) {
    const hits = searchVenues(venueInput.value), q = norm(venueInput.value);
    chooseVenue(hits[0] && (hits.length === 1 || [hits[0].key, ...hits[0].aliases].includes(q)) ? hits[0] : null);
  }
  else chooseVenue(null);
}, 150));
$('#venueList').addEventListener('mousedown', e => {
  const li = e.target.closest('li[role=option]');
  if (li) { e.preventDefault(); chooseVenue(shown[+li.dataset.i]); }
});
$('#venueClear').addEventListener('click', () => { chooseVenue(null); venueInput.focus(); });

backend.venues().catch(e => { $('#status').textContent = e.message; return []; }).then(vs => {
  venues = vs; sortForBrowsing();
  venueInput.placeholder = `Search ${venues.length} venues: iclr, acl…`;
  const saved = venues.find(v => v.key === store.get('pf.venue'));
  chooseVenue(saved || null);
});
$('#identity').value = store.get('pf.identity') || '';
$('#allow').value = store.get('pf.allow') || '';
$('#online').checked = store.get('pf.online') === '1';

function pick(f) {
  if (!f) return;
  file = f;
  $('#dropTitle').textContent = f.name;
  $('#dropSub').textContent = (f.size / 1024 / 1024).toFixed(2) + ' MB · click to change';
  drop.classList.add('has-file');
  if (typeof refreshGuide === 'function') refreshGuide();
  $('#run').disabled = false;
  check();
}
const drop = $('#drop');
drop.addEventListener('click', () => $('#file').click());
drop.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') $('#file').click(); });
$('#file').addEventListener('change', e => pick(e.target.files[0]));
['dragenter','dragover'].forEach(t => drop.addEventListener(t, e => { e.preventDefault(); drop.classList.add('hover'); }));
['dragleave','drop'].forEach(t => drop.addEventListener(t, e => { e.preventDefault(); drop.classList.remove('hover'); }));
drop.addEventListener('drop', e => pick(e.dataTransfer.files[0]));
$('#run').addEventListener('click', check);

const split = s => s.split(',').map(x => x.trim()).filter(Boolean);
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));

async function check() {
  if (!file) return;
  store.set('pf.identity', $('#identity').value); store.set('pf.allow', $('#allow').value);
  store.set('pf.online', $('#online').checked ? '1' : '0');
  const options = {venue: venueKey, max_pages: $('#maxPages').value || null,
                   identity: split($('#identity').value), allow_urls: split($('#allow').value),
                   results: await readResults(), online: $('#online').checked};
  scrollToResults = true;
  $('#run').disabled = true; $('#run').textContent = 'Checking…';
  if (options.online) $('#status').textContent = 'Checking references online…';
  try {
    const data = await backend.check(file, options);
    render(data);
    if (options.online && backend.citations) {
      const extra = await backend.citations(file, step => {
        $('#status').textContent = step.step === 'lookup'
          ? `Checking references: ${step.progress[0]} of ${step.progress[1]}`
          : step.step === 'retractions' ? 'Checking for retractions…' : 'Looking for related work…';
      });
      render(await backend.merge(data, extra));
    }
    $('#status').textContent = '';
  } catch (e) {
    $('#status').textContent = '';
    $('#results').innerHTML = `<div class="card err-box">${esc(e.message)}</div>`;
  } finally {
    $('#run').disabled = false; $('#run').textContent = 'Check again';
    if (!$('#status').textContent) $('#status').textContent = 'Done. Change anything to check again.';
  }
}

async function readResults() {
  const out = [];
  for (const f of $('#resultFiles').files) {
    const bytes = new Uint8Array(await f.arrayBuffer());
    let bin = ''; for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
    out.push({name: f.name, b64: btoa(bin)});
  }
  return out;
}
$('#resultFiles').addEventListener('change', () => { if (file) check(); });

function render(data) {
  const n = s => data.findings.filter(f => f.severity === s).length;
  const [e, w] = [n('error'), n('warning')];
  let html = `<div class="results-head"><h2>Your report</h2><span class="loc">${esc(data.file)}${data.venue ? ' · ' + esc(data.venue) : ''}</span></div>`
    + renderScore(data) + `<div class="card"><h3 style="margin:0 0 10px;font-size:15px">Everything that was found</h3><div class="summary">`;
  if (!e && !w) html += `<span class="pill ok">No problems found</span>`;
  if (e) html += `<span class="pill error">${e} error${e > 1 ? 's' : ''}</span>`;
  if (w) html += `<span class="pill warning">${w} warning${w > 1 ? 's' : ''}</span>`;
  html += `<span class="loc">${esc(data.file)}${data.venue ? ' · ' + esc(data.venue) : ''}</span></div>`;
  for (const f of data.findings) {
    html += `<div class="f"><div class="head"><span class="pill ${f.severity}">${f.severity}</span>
      <span class="msg">${esc(f.message)}</span></div>
      <div class="head"><span class="rule">${esc(f.rule)}</span><span class="loc">${esc(f.location)}</span></div>
      ${f.snippet ? (/^https:\/\/[^\s"]+$/.test(f.snippet)
        ? `<div class="snip"><a href="${esc(f.snippet)}" target="_blank" rel="noopener">${esc(f.snippet)}</a></div>`
        : `<div class="snip">${esc(f.snippet)}</div>`) : ''}
      ${f.hint ? `<div class="hint">💡 ${esc(f.hint)}</div>` : ''}</div>`;
  }
  if (!data.venue) html += `<p class="loc">Pick a venue to also check the page limit.</p>`;
  if ((data.skipped || []).includes('anonymity')) html += `<p class="loc">${esc(data.venue_info.name)} is single-blind, so anonymity checks were skipped.</p>`;
  if (data.venue_info && !data.venue_info.verified) html += `<p class="loc">The ${esc(data.venue_info.name)} rules here are unverified. Check them against <a href="${esc(data.venue_info.source)}" target="_blank" rel="noopener">the official call</a>.</p>`;
  html += `</div>`;
  html += renderNotation(data.notation);
  $('#results').innerHTML = html;
  if (scrollToResults) { scrollToResults = false; $('#results').scrollIntoView({behavior: 'smooth', block: 'start'}); }
  wireReport(data);
  const copy = $('#copyNotation');
  if (copy) copy.addEventListener('click', () => {
    navigator.clipboard.writeText(data.notation.latex).then(() => { copy.textContent = 'Copied'; });
  });
}

// The report on the page: score, verdict, every rule that cost points, what was not checked, and buttons that copy
// the whole report (findings included) as Markdown, optionally with a request in front for pasting into an AI chat.
const VERDICT_CLASS = {ready: 'ok', almost: 'info', 'needs-work': 'warning', 'not-ready': 'error'};
const STATUS = {checked: ['✓', 'ok', 'Checked'], partial: ['!', 'warning', 'Partly checked'], 'not-checked': ['–', 'muted', 'Not checked']};
function renderScore(data) {
  const rd = data.readiness;
  if (!rd) return '';
  const cls = VERDICT_CLASS[rd.verdict];
  let rows = '';
  for (const d of rd.deductions) {
    rows += `<li><span class="minus">−${d.points}</span> ${esc(d.title)} <span class="rule">${esc(d.rule)}</span>${d.count > 1 ? ` <span class="loc">×${d.count}</span>` : ''}</li>`;
  }
  const uiNote = t => String(t || '').replace(/Run with --online \(or tick the box in the web UI\) to/, 'Turn on step 5 to')
    .replace(/Add your names \(--identity, or the names field in the web UI\)/, 'Add your names (step 3)');
  const cov = (data.coverage || []).map(c => { const [icon, k, word] = STATUS[c.status];
    return `<li><span class="st ${k}">${icon}</span> <strong>${esc(c.label)}</strong> <span class="loc">${word}${c.note ? ': ' + esc(uiNote(c.note)) : ''}</span></li>`; }).join('');
  return `<div class="card score"><div class="scorehead">
      <div class="big ${cls}" aria-label="Readiness score ${rd.score} out of 100">${rd.score}<small>/100</small></div>
      <div><div class="verdict ${cls}">${esc(rd.label)}</div><div>${esc(rd.summary)}</div></div></div>
    <h3>What lowers the score</h3>
    ${rows ? `<div class="loc">Biggest first. Fixing a row gives its points back.</div><ul class="ded">${rows}</ul>` : '<div class="loc">Nothing. Every check that ran came back clean.</div>'}
    ${cov ? `<h3>What was checked</h3><div class="loc">The score only covers what was checked.</div><ul class="cov">${cov}</ul>` : ''}
    <h3>Share the report</h3>
    <div class="loc">“Copy for AI” lets you paste it into ChatGPT, Claude or Gemini and ask for help with the fixes.</div>
    <div class="actions">
      <button id="copyAI" type="button">Copy for AI</button>
      <button id="copyMd" type="button" class="secondary">Copy as Markdown</button>
      <button id="downloadMd" type="button" class="secondary">Download .md</button>
    </div>
    <details class="preview"><summary>Show the text that gets copied</summary><pre id="reportText">${esc(data.report_markdown || '')}</pre></details>
    <div class="loc">The report quotes your paper, so only paste it where that’s fine.</div></div>`;
}
function wireReport(data) {
  const flash = (btn, text) => { const old = btn.textContent; btn.textContent = text; setTimeout(() => { btn.textContent = old; }, 1600); };
  const copy = (btn, text) => navigator.clipboard.writeText(text).then(() => flash(btn, 'Copied'), () => {
    const pre = $('#reportText'); pre.parentElement.open = true;
    const range = document.createRange(); range.selectNodeContents(pre);
    const sel = getSelection(); sel.removeAllRanges(); sel.addRange(range);
    flash(btn, 'Press Ctrl+C / ⌘C');
  });
  const ai = $('#copyAI'), md = $('#copyMd'), dl = $('#downloadMd');
  if (ai) ai.addEventListener('click', () => copy(ai, data.report_ai));
  if (md) md.addEventListener('click', () => copy(md, data.report_markdown));
  if (dl) dl.addEventListener('click', () => {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([data.report_markdown], {type: 'text/markdown'}));
    a.download = data.file.replace(/\.[^.]+$/, '') + '-blindlint-report.md';
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  });
}

function renderNotation(nt) {
  if (!nt || !nt.rows.length) return '';
  let rows = '';
  for (const r of nt.rows) {
    rows += `<tr><td><code>${esc(r.symbol)}</code></td><td>${r.meaning ? esc(r.meaning) : '<span class="none">not found in the text</span>'}</td>
      <td class="loc">${esc(r.defined_at)}</td><td class="loc">${r.uses}</td></tr>`;
  }
  return `<div class="card nt"><details><summary>Notation table: ${nt.rows.length} symbols found in the LaTeX source</summary>
    <p class="loc">Each symbol with the meaning read from the sentence that introduces it. Check the meanings before you paste the table into your paper or thesis.</p>
    <table><thead><tr><th>Symbol (LaTeX)</th><th>Meaning</th><th>Defined at</th><th>Uses</th></tr></thead><tbody>${rows}</tbody></table>
    <button id="copyNotation" type="button">Copy as a LaTeX table</button></details></div>`;
}

// ---------------------------------------------------------------------------------------------------------------
// The checks overview on the right is a fixed grid: it only updates each check's status as the form is filled in,
// and never swaps its content. Details (what a step is for, what a check looks for) open on click in a drawer that
// slides in from the right (a bottom sheet on phones). Esc, the × button or a click outside closes it.
// ---------------------------------------------------------------------------------------------------------------
const WHERE = '{{WHERE}}';
const CHECKS = [
  {id: 'anonymity', title: 'Anonymity', desc: 'Anything that tells reviewers who wrote the paper.',
   rules: ['Names or affiliations under the title', 'Your name in the PDF file info', 'Email addresses', 'Your names anywhere in the text',
     'Links to your GitHub or homepage', 'Acknowledgements and grant numbers', '“Our previous work [12]”', 'Template left in camera-ready mode']},
  {id: 'pages', title: 'Page and word limits', desc: 'Fits the venue’s page or word limit and has the sections it requires.',
   rules: ['Main text too long', 'Whole PDF over the total cap', 'Missing required sections, like “Limitations”']},
  {id: 'numbers', title: 'Numbers', desc: 'Numbers agree with each other and with your experiment logs.',
   rules: ['Abstract and body disagree', 'A table value with fewer decimals than its column', 'A number that differs from your logs',
     'A number rounded twice or cut off', 'One result printed two ways', 'Table numbers your logs don’t have']},
  {id: 'notation', title: 'Math notation', desc: 'Each symbol is defined once and used one way.',
   rules: ['Used before it is defined', 'Never defined', 'One symbol, two meanings', 'One meaning, two symbols',
     'One letter in two bold styles', 'A macro changed halfway through'],
   extra: 'Bonus: a table of every symbol, ready to paste into LaTeX.'},
  {id: 'refs', title: 'Real references', desc: 'Every reference exists, with the right authors and year.',
   rules: ['A wrong DOI or arXiv ID', 'A paper no database knows', 'Wrong authors', 'Wrong year']},
  {id: 'retracted', title: 'Retractions', desc: 'None of the papers you cite were retracted.',
   rules: ['Retracted or withdrawn papers', 'Papers with an expression of concern']},
  {id: 'related', title: 'Related work', desc: 'Papers close to your references that you don’t cite yet.',
   rules: ['Suggestions only. They never lower your score.']},
  {id: 'selfcite', title: 'Self-citation', desc: 'How often you cite yourself, compared with typical papers.',
   rules: ['Self-citation far above normal']},
  {id: 'score', title: 'Score & report', desc: 'A score out of 100 and a fix list, biggest problems first.',
   rules: ['Each problem costs points; fixing it gives them back', 'Copy the report for an AI chat, or download it']},
];

function formState() {
  const name = file ? file.name.toLowerCase() : '';
  const kind = !file ? null : name.endsWith('.pdf') ? 'pdf' : name.endsWith('.bib') ? 'bib' : 'tex';
  const v = venues.find(x => x.key === venueKey);
  return {kind, venue: v, limit: !!(v || $('#maxPages').value), identity: !!$('#identity').value.trim(),
    results: $('#resultFiles').files.length, online: $('#online').checked};
}
// [status, short label for the tile, one sentence for the drawer]
function checkStatus(id, s) {
  const ON = () => ['on', 'Ready', ''];
  const PART = (short, why) => ['partial', short, why], OFF = (short, why) => ['off', short, why];
  switch (id) {
    case 'anonymity':
      if (s.venue && s.venue.review === 'single-blind') return OFF('Skipped', `${s.venue.name} uses single-blind review, so names are allowed.`);
      if (s.kind === 'bib') return OFF('Needs the paper', 'A .bib file alone has no author block to check.');
      if (!s.identity) return PART('Add your names', 'Add your names (step 3) to search the whole text, not only the title block, emails and links.');
      return ON();
    case 'pages':
      if (!s.limit) return OFF('Pick a venue', 'Pick a venue or enter a page limit (step 2).');
      if (s.kind === 'bib') return OFF('Needs the PDF', 'Counting pages needs the PDF.');
      if (s.kind === 'tex') return s.venue && (s.venue.max_words || s.venue.max_abstract_words)
        ? PART('Words and sections', 'Counting pages needs the PDF. Word limits and required sections are checked.')
        : PART('Sections only', 'Counting pages needs the PDF. Required sections are checked.');
      return ON();
    case 'numbers':
      if (s.kind === 'bib') return OFF('Needs the paper', 'A .bib file has no numbers to check.');
      if (s.kind === 'pdf') return PART('Basic', 'Upload the LaTeX .zip to also check tables and logs.');
      if (!s.results) return PART('Basic', 'Add result files (step 4) to compare with your logs.');
      return ON();
    case 'notation':
      if (s.kind === 'bib') return OFF('Needs the paper', 'A .bib file has no math to check.');
      if (s.kind === 'pdf') return PART('Basic', 'Upload the LaTeX .zip to run every notation check.');
      return s.kind ? ON() : PART('Best with LaTeX', 'Works best with the LaTeX .zip.');
    case 'refs': case 'retracted': case 'related':
      return s.online ? ON() : OFF('Turn on step 5', 'Turn on “Check my references online” (step 5).');
    case 'selfcite':
      return s.identity ? ON() : OFF('Add your names', 'Add your names (step 3).');
    default:
      return ON();
  }
}

const PRIVACY = WHERE === 'browser' ? 'Your file stays in this browser tab. It is never uploaded.' : 'Your file stays on this computer. It is never uploaded.';
const HELP = {
  paper: {step: 1, title: 'Your paper', lead: 'The file you plan to submit. This is the only thing you must add.', turns: ['anonymity', 'pages', 'numbers', 'notation'],
    sections: [
      ['Which file?', `<ul><li><strong>PDF</strong>: best for anonymity and page limits.</li>
        <li><strong>LaTeX .zip</strong>: also checks math and numbers. In Overleaf: Menu → Download → Source.</li>
        <li><strong>.bib</strong>: checks only your references.</li></ul>`],
      ['Privacy', `<p class="note">${PRIVACY}</p>`]]},
  venue: {step: 2, title: 'Venue', lead: 'Where you are submitting. We apply its page limit and rules.', turns: ['pages', 'anonymity'],
    sections: [
      ['How', '<p>Type a name like <code>neurips</code> or <code>acl</code>, or a field like <code>robotics</code>. Not listed? Enter a page limit instead.</p>'],
      ['Good to know', '<p class="note">Venues marked “unverified” use last year’s rules. Double-check the official call.</p>']]},
  you: {step: 3, title: 'About you', lead: 'Lets us find your name anywhere in the paper, not just under the title.', turns: ['anonymity', 'selfcite'],
    sections: [
      ['Your names', '<p>All authors, your lab or university, and your GitHub username, separated by commas.</p><div class="ex">Jane Doe, John Roe, Example University, janedoe</div>'],
      ['Links to ignore', '<p>Tools or datasets you link to, like <code>github.com/pytorch/</code>, so we don’t flag them as yours.</p>'],
      ['Privacy', '<p class="note">Saved only in this browser, so you don’t retype it.</p>']]},
  results: {step: 4, title: 'Result files', lead: 'Checks that the numbers in your paper match your experiment logs.', turns: ['numbers'],
    sections: [
      ['How', `<p>In LaTeX, write <code>\\pfnum{cifar10/acc}{93.4}</code> instead of <code>93.4</code>. We look up <code>cifar10/acc</code> in your files.</p>`],
      ['Files', '<p>JSON, CSV or TensorBoard logs.</p>'],
      ['Skip it?', '<p class="note">That’s fine. We still catch numbers that disagree inside the paper.</p>']]},
  online: {step: 5, title: 'References', lead: 'Checks that every reference is real and not retracted.', turns: ['refs', 'retracted', 'related'],
    sections: [
      ['What is sent', '<p>Only your reference list: titles, authors and DOIs. Never the paper.</p><p class="note">{{ONLINE_NOTE}}</p>'],
      ['How long', '<p>About a minute for a typical paper.</p>']]},
  overleaf: {title: 'Check from Overleaf', lead: 'Check your Overleaf project in one click, without downloading anything.',
    sections: [
      ['Set up once', '<p>Drag the “Check with blindlint” button to your bookmarks bar.</p>'],
      ['Use it', '<p>Open your project in Overleaf and click the bookmark. It brings the project source here and checks it in this browser. Works on free plans.</p>'],
      ['More', '<p><a href="https://github.com/longvandt/blindlint/blob/main/docs/INTEGRATIONS.md#overleaf" target="_blank" rel="noopener">Other ways to use it with Overleaf</a></p>']]},
};

function tile(c, s) {
  const [st, short] = checkStatus(c.id, s);
  const icon = {on: '✓', partial: '!', off: '–'}[st];
  return `<li><button type="button" class="tile" data-check="${c.id}" aria-haspopup="dialog" aria-expanded="false">
    <span class="dot ${st}" aria-hidden="true">${icon}</span><span><b>${esc(c.title)}</b><small class="${st}">${esc(short)}</small></span></button></li>`;
}
function renderTiles() {
  const s = formState(), stats = CHECKS.map(c => checkStatus(c.id, s)[0]);
  const on = stats.filter(x => x === 'on').length, part = stats.filter(x => x === 'partial').length;
  $('#tiles').innerHTML = CHECKS.map(c => tile(c, s)).join('');
  $('#tally').textContent = `${on} of ${CHECKS.length} ready`;
  $('#tallyBar').style.width = Math.round(100 * (on + part / 2) / CHECKS.length) + '%';
  if (drawerKey) markOpener();
}

// The drawer
let drawerKey = null, opener = null;
function checkHTML(id) {
  const c = CHECKS.find(x => x.id === id), [st, short, why] = checkStatus(id, formState());
  const icon = {on: '✓', partial: '!', off: '–'}[st];
  return {eyebrow: 'Check', title: c.title, body: `<p class="lead">${esc(c.desc)}</p>
    <div class="state ${st}"><span class="dot ${st}" aria-hidden="true">${icon}</span><span><strong>${esc(short)}</strong>${why ? '. ' + esc(why) : ''}</span></div>
    <h4>Looks for</h4><ul>${c.rules.map(r => `<li>${esc(r)}</li>`).join('')}</ul>${c.extra ? `<p style="margin-top:10px">${esc(c.extra)}</p>` : ''}`};
}
function helpHTML(key) {
  const h = HELP[key];
  const turns = h.turns ? `<h4>Turns on</h4><div class="chips">${h.turns.map(id =>
    `<button type="button" data-check="${id}">${esc(CHECKS.find(c => c.id === id).title)}</button>`).join('')}</div>` : '';
  return {eyebrow: h.step ? `Step ${h.step} of 5` : 'Tip', title: h.title,
    body: `<p class="lead">${h.lead}</p>` + h.sections.map(([t, b]) => `<h4>${esc(t)}</h4>${b}`).join('') + turns};
}
function fillDrawer() {
  const d = drawerKey.startsWith('check:') ? checkHTML(drawerKey.slice(6)) : helpHTML(drawerKey.slice(5));
  $('#drawerEyebrow').textContent = d.eyebrow; $('#drawerTitle').textContent = d.title; $('#drawerBody').innerHTML = d.body;
}
function markOpener() {
  for (const b of document.querySelectorAll('[aria-expanded][data-check],[aria-expanded][data-help]')) {
    const key = b.dataset.check ? 'check:' + b.dataset.check : 'help:' + b.dataset.help;
    b.setAttribute('aria-expanded', String(key === drawerKey));
  }
}
function openDrawer(key, from) {
  if (!$('#drawer').classList.contains('open')) opener = from;
  drawerKey = key; fillDrawer(); markOpener();
  $('#drawer').classList.add('open'); $('#scrim').classList.add('open');
  $('#drawerBody').scrollTop = 0;
  $('#drawer').focus({preventScroll: true});
}
function closeDrawer() {
  if (!drawerKey) return;
  drawerKey = null; markOpener();
  $('#drawer').classList.remove('open'); $('#scrim').classList.remove('open');
  if (opener && document.contains(opener)) opener.focus({preventScroll: true});
  opener = null;
}
document.addEventListener('click', e => {
  const t = e.target.closest('[data-help],[data-check]');
  if (t) {
    const key = t.dataset.check ? 'check:' + t.dataset.check : 'help:' + t.dataset.help;
    if (key === drawerKey && !$('#drawer').contains(t)) closeDrawer(); else openDrawer(key, $('#drawer').contains(t) ? opener : t);
    return;
  }
  if (drawerKey && !$('#drawer').contains(e.target)) closeDrawer();
});
$('#drawerClose').addEventListener('click', closeDrawer);
document.addEventListener('keydown', e => { if (e.key === 'Escape' && drawerKey && e.target.id !== 'venue') closeDrawer(); });

function refreshGuide() {
  for (const [key, done] of [['paper', !!file], ['venue', formState().limit], ['you', !!$('#identity').value.trim()],
    ['results', $('#resultFiles').files.length > 0], ['online', $('#online').checked]]) {
    $('#step-' + key).classList.toggle('done', done);
  }
  renderTiles();
  if (drawerKey && drawerKey.startsWith('check:')) fillDrawer();
}
for (const id of ['#identity', '#allow', '#maxPages']) $(id).addEventListener('input', refreshGuide);
for (const id of ['#online', '#resultFiles', '#file']) $(id).addEventListener('change', refreshGuide);
refreshGuide();
</script>
</body>
</html>
"""


SERVER_BACKEND = """<script>
const backend = {
  venues: () => fetch('/api/venues').then(r => r.json()),
  async check(file, options) {
    const {results, ...rest} = options;
    const head = new TextEncoder().encode(results && results.length ? JSON.stringify(results) : '');
    const r = await fetch('/api/check', {method: 'POST', body: new Blob([head, file]),
      headers: {'X-Filename': encodeURIComponent(file.name), 'X-Options': encodeURIComponent(JSON.stringify(rest)),
                'X-Results-Length': String(head.length)}});
    const data = await r.json();
    if (!r.ok) throw new Error(data.error || 'check failed');
    return data;
  },
};
</script>"""

# Runs the same Python package inside the browser with Pyodide. py.zip holds blindlint and pypdf.
PYODIDE_BACKEND = """<script>
const PYODIDE_URL = "{{PYODIDE_URL}}";
let booting = null;
function boot() {
  if (!booting) booting = (async () => {
    const status = document.getElementById('status');
    status.textContent = 'Loading the checker (about 10 MB, first visit only)…';
    await new Promise((ok, fail) => {
      const s = document.createElement('script'); s.src = PYODIDE_URL + 'pyodide.js'; s.onload = ok;
      s.onerror = () => fail(new Error('Could not load Pyodide from ' + PYODIDE_URL)); document.head.appendChild(s);
    });
    const py = await loadPyodide({indexURL: PYODIDE_URL});
    const zip = await fetch('py.zip');
    if (!zip.ok) throw new Error('Could not load py.zip');
    py.unpackArchive(await zip.arrayBuffer(), 'zip', {extractDir: '/home/pyodide/pylib'});
    py.runPython("import sys; sys.path.insert(0, '/home/pyodide/pylib'); from blindlint import api");
    if (!file) status.textContent = 'Ready. Add your paper to start.'; else status.textContent = '';
    return py;
  })();
  return booting;
}
function pyError(e) {
  const lines = String(e.message || e).trim().split('\\n');
  return new Error(lines[lines.length - 1].replace(/^\\w+(Error|Exception): /, ''));
}
document.addEventListener('click', async e => {
  if (e.target.id !== 'sample') return;
  e.preventDefault();
  const r = await fetch('leaky-paper.pdf');
  if (r.ok) pick(new File([await r.blob()], 'leaky-paper.pdf', {type: 'application/pdf'}));
});
const backend = {
  async venues() {
    const py = await boot();
    return JSON.parse(py.runPython('import json; json.dumps(api.venues())'));
  },
  async check(file, options) {
    const py = await boot();
    const path = '/tmp/upload-' + Date.now();
    py.FS.writeFile(path, new Uint8Array(await file.arrayBuffer()));
    const fn = py.globals.get('api').check_file_json;
    try { return JSON.parse(fn(path, file.name, JSON.stringify(options))); }
    catch (e) { throw pyError(e); }
    finally { fn.destroy(); }
  },
  async merge(data, extra) {
    const py = await boot();
    const fn = py.globals.get('api').add_citation_findings_json;
    try { return JSON.parse(fn(JSON.stringify(data), JSON.stringify(extra))); }
    finally { fn.destroy(); }
  },
  // Only reference titles leave the browser: Python decides what to ask, JavaScript fetches it.
  async citations(file, progress) {
    const py = await boot();
    const path = '/tmp/cite-' + Date.now();
    py.FS.writeFile(path, new Uint8Array(await file.arrayBuffer()));
    const make = py.globals.get('api').citation_session;
    let sess;
    try { sess = make(path, file.name); }
    catch (e) { throw pyError(e); }
    finally { make.destroy(); py.FS.unlink(path); }
    const last = {};
    const sleep = ms => new Promise(r => setTimeout(r, ms));
    try {
      for (;;) {
        const step = JSON.parse(sess.next());
        if (step.done) return step.findings;
        progress(step);
        let status = 0, body = '';
        for (let attempt = 0; attempt < 2; attempt++) {
          const wait = (last[step.source] || 0) + step.interval * 1000 - Date.now();
          if (wait > 0) await sleep(wait);
          last[step.source] = Date.now();
          try { const r = await fetch(step.url, {headers: step.headers}); status = r.status; body = await r.text(); }
          catch (e) { status = 0; body = ''; }  // offline, blocked, or a 429 sent without CORS headers
          // Semantic Scholar's keyless pool often refuses; the other sources are worth a second try
          if (status !== 429 && (status !== 0 || step.source === 'Semantic Scholar')) break;
          await sleep(3000);
        }
        sess.feed(status, body);
      }
    } finally { sess.destroy(); }
  },
};
</script>"""


ONLINE_NOTE_SERVER = "Looked up in Crossref, DBLP, Semantic Scholar, OpenAlex and arXiv. Answers are cached for a month."
ONLINE_NOTE_BROWSER = "Looked up in Crossref, Semantic Scholar, OpenAlex and doi.org, straight from your browser."


OVERLEAF_CARD = """<div class="card overleaf">
        <p><strong>Writing in Overleaf?</strong> Drag this to your bookmarks bar:</p>
        <p class="bmrow"><a class="bm" href="{{BOOKMARKLET}}" title="Drag me to your bookmarks bar"
          onclick="event.preventDefault(); alert('Drag this button to your bookmarks bar, then click the bookmark while a project is open in Overleaf.')">Check with blindlint</a>
          <button type="button" class="help" data-help="overleaf" aria-haspopup="dialog" aria-expanded="false" aria-label="What's this: Overleaf bookmark">?</button></p>
      </div>"""


LOGO = (
    '<svg viewBox="0 0 64 64" aria-hidden="true"><rect width="64" height="64" rx="14" fill="var(--accent)"/>'
    '<path d="M9 24 C19 38 45 38 55 24" fill="none" stroke="var(--mark)" stroke-width="4.5" stroke-linecap="round"/>'
    '<path d="M15 32 l-4 5 M25 36 l-2 6 M39 36 l2 6 M49 32 l4 5" stroke="var(--mark)" stroke-width="3.5" stroke-linecap="round"/>'
    '<rect x="9" y="47" width="46" height="7" rx="1" fill="var(--brand)"/></svg>'
)
FAVICON = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="14" fill="#111111"/>'
    '<path d="M9 24 C19 38 45 38 55 24" fill="none" stroke="#fff" stroke-width="4.5" stroke-linecap="round"/>'
    '<path d="M15 32 l-4 5 M25 36 l-2 6 M39 36 l2 6 M49 32 l4 5" stroke="#fff" stroke-width="3.5" stroke-linecap="round"/>'
    '<rect x="9" y="47" width="46" height="7" rx="1" fill="#E63312"/></svg>'
)
SUBTITLE = "Get a readiness score and a fix list in seconds. "
SAMPLE = '<p class="sample">No paper at hand? <a href="#" id="sample">Try a sample with planted problems</a></p>'


HELP_STEPS = {"paper": "Your paper", "venue": "Venue", "you": "About you", "results": "Result files", "online": "References"}


def render_page(mode: str, pyodide_url: str = "", site_url: str = DEMO_URL) -> str:
    from urllib.parse import quote

    local = mode == "server"
    page = (
        PAGE.replace("{{LOGO}}", LOGO)
        .replace("{{FAVICON}}", quote(FAVICON))
        .replace("{{WHERE}}", "computer" if local else "browser")
        .replace("{{PRIVACY_SHORT}}", "Runs on your computer" if local else "Runs in your browser")
        .replace(
            "{{PRIVACY_LONG}}",
            "Your paper is checked on this computer and never uploaded."
            if local
            else "Your paper is checked inside this browser tab and never uploaded.",
        )
        .replace("{{ONLINE_NOTE}}", ONLINE_NOTE_SERVER if local else ONLINE_NOTE_BROWSER)
    )
    for key, title in HELP_STEPS.items():
        page = page.replace(
            "{{HELP:" + key + "}}",
            f'<button type="button" class="help" data-help="{key}" aria-haspopup="dialog" aria-expanded="false" '
            f'aria-label="What\'s this: {title}" title="What\'s this?">?</button>',
        )
    if local:
        return (
            page.replace("{{BACKEND}}", SERVER_BACKEND)
            .replace("{{EXTRA}}", "")
            .replace("{{SAMPLE}}", "")
            .replace("{{SUBTITLE}}", SUBTITLE + "Your file stays on this computer.")
            .replace("{{FOOTER}}", f"blindlint {__version__} · running locally")
        )
    receiver = f"<script>{RECEIVER}</script>"
    card = OVERLEAF_CARD.replace("{{BOOKMARKLET}}", html.escape(bookmarklet(site_url), quote=True))
    return (
        page.replace("{{BACKEND}}", PYODIDE_BACKEND.replace("{{PYODIDE_URL}}", pyodide_url) + receiver)
        .replace("{{EXTRA}}", card)
        .replace("{{SAMPLE}}", SAMPLE)
        .replace("{{SUBTITLE}}", SUBTITLE + "Free, open source, and your file never leaves your browser.")
        .replace(
            "{{FOOTER}}",
            f"blindlint {__version__} · running in your browser with Pyodide · "
            '<a href="https://github.com/longvandt/blindlint">Source, command line and GitHub Action</a>',
        )
    )
