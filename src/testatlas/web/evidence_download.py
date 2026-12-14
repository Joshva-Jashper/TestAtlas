"""A static fragment-to-header bridge; no credentials enter server URLs or browser storage."""

import base64
from hashlib import sha256

SCRIPT = """(() => {
  let grant = '';
  let generation = 0;
  const status = document.getElementById('status');
  const button = document.getElementById('download');
  function readGrant() {
    const incoming = location.hash.startsWith('#grant=') ? location.hash.slice(7) : '';
    history.replaceState(null, '', location.pathname);
    generation += 1;
    grant = incoming.length <= 2048 && /^[A-Za-z0-9_-]+\\.[A-Za-z0-9_-]{43}$/.test(incoming)
      ? incoming : '';
    button.disabled = !grant;
    status.textContent = grant ? 'Use this short-lived link to download one evidence file.' :
      'Evidence link is invalid or expired.';
  }
  window.addEventListener('hashchange', readGrant);
  readGrant();
  button.addEventListener('click', async () => {
    if (!grant) return;
    const active = generation;
    button.disabled = true;
    const authorization = 'Bearer ' + grant;
    grant = '';
    status.textContent = 'Downloading evidence…';
    try {
      const response = await fetch('/api/v1/evidence-downloads', {
        method: 'POST', headers: {Authorization: authorization}, credentials: 'omit',
        cache: 'no-store', redirect: 'error', referrerPolicy: 'no-referrer'
      });
      if (active !== generation) return;
      if (!response.ok) {
        status.textContent = response.status === 410 ? 'Evidence expired under retention.' :
          'Evidence link is invalid, expired, or unavailable.';
        return;
      }
      const blob = await response.blob();
      if (active !== generation) return;
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = (response.headers.get('Content-Disposition') || '')
        .match(/filename="([A-Za-z0-9_.-]+)"/)?.[1] || 'evidence.bin';
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      setTimeout(() => URL.revokeObjectURL(url), 30000);
      status.textContent = 'Evidence download started.';
    } catch (_) {
      if (active === generation) status.textContent = 'Evidence download is unavailable.';
    }
  });
})();"""


def download_page():
    script_hash = base64.b64encode(sha256(SCRIPT.encode()).digest()).decode()
    return (
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>Download TestAtlas evidence</title><main><h1>Download evidence</h1>"
        '<p id="status" role="status">Use this short-lived link to download one evidence file.</p>'
        '<button id="download" disabled>Download evidence</button></main>'
        f"<script>{SCRIPT}</script></html>",
        "default-src 'none'; connect-src 'self'; "
        f"script-src 'sha256-{script_hash}'; base-uri 'none'; form-action 'none'; "
        "frame-ancestors 'none'",
    )
