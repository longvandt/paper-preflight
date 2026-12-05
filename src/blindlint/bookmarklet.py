"""A bookmarklet that checks the open Overleaf project in the in-browser demo.

Overleaf has no plugin API, but a bookmark can run a few lines of JavaScript on the Overleaf page. Clicked in a
project, the bookmarklet downloads the project's source zip with the user's own Overleaf session (the same request
as Menu > Download > Source), opens the demo page, and hands the zip to it with window.postMessage, addressed to the
demo's origin only. The demo checks it with Pyodide inside the browser, so the project never reaches a server other
than Overleaf. It works on free Overleaf plans and on self-hosted Overleaf, because it needs no Git access.
"""

from __future__ import annotations

import re
import urllib.parse

DEMO_URL = "https://longvandt.github.io/blindlint/"

# Messages between the Overleaf tab and the demo tab.
READY = "blindlint:ready"
FILE = "blindlint:file"

_SOURCE = """
(() => {
  const D = '{{DEMO}}';
  const m = location.pathname.match(/\\/project\\/([0-9a-f]{24})/);
  if (!m) { alert('blindlint: open one of your Overleaf projects first, then click the bookmark again.'); return; }
  const w = window.open(D + '#from=overleaf', '_blank');
  if (!w) { alert('blindlint: allow pop-ups for this site, then click the bookmark again.'); return; }
  const name = (document.title.split(' - ')[0] || 'overleaf-project').trim().replace(/[\\\\/:*?"<>|]/g, '_') + '.zip';
  let zip = null, ready = false;
  const send = () => { if (zip && ready) w.postMessage({type: '{{FILE}}', name, data: zip}, new URL(D).origin); };
  addEventListener('message', e => {
    if (e.source === w && e.data && e.data.type === '{{READY}}') { ready = true; send(); }
  });
  fetch('/project/' + m[1] + '/download/zip', {credentials: 'same-origin'})
    .then(r => { if (!r.ok) throw new Error('Overleaf answered ' + r.status); return r.arrayBuffer(); })
    .then(b => { zip = b; send(); })
    .catch(e => { w.close(); alert('blindlint could not download this project: ' + e.message); });
})();
"""


def bookmarklet_source(demo_url: str = DEMO_URL) -> str:
    return _SOURCE.replace("{{DEMO}}", demo_url).replace("{{FILE}}", FILE).replace("{{READY}}", READY).strip()


def bookmarklet(demo_url: str = DEMO_URL) -> str:
    """The javascript: URL to put in a bookmark."""
    lines = [ln.strip() for ln in bookmarklet_source(demo_url).splitlines()]
    code = re.sub(r"\s+", " ", " ".join(lines))
    # Percent-encode everything but plain punctuation, so "#", "%", quotes and spaces survive bookmark managers.
    return "javascript:" + urllib.parse.quote(code, safe="()[]{}=!;:,.'/+*_~-")


# The demo page's side: tell the opener we are ready, accept one zip from it, then check it like a dropped file.
RECEIVER = """
if (window.opener && /^#from=/.test(location.hash)) {
  const from = location.hash.slice(6);
  let got = false;
  const hello = setInterval(() => {
    if (got || window.opener === null) return clearInterval(hello);
    try { window.opener.postMessage({type: '{{READY}}'}, '*'); } catch (e) { clearInterval(hello); }
  }, 300);
  setTimeout(() => clearInterval(hello), 120000);
  addEventListener('message', e => {
    const d = e.data;
    if (got || e.source !== window.opener || !d || d.type !== '{{FILE}}' || !(d.data instanceof ArrayBuffer)) return;
    got = true;
    clearInterval(hello);
    const host = (() => { try { return new URL(e.origin).hostname; } catch (_) { return 'the other tab'; } })();
    pick(new File([d.data], String(d.name || 'project.zip'), {type: 'application/zip'}));
    document.getElementById('dropSub').textContent =
      `Sent from ${from === 'overleaf' ? 'your Overleaf project on ' : ''}${host}; it stays in this browser · click to choose another file`;
  });
}
""".replace("{{READY}}", READY).replace("{{FILE}}", FILE)
