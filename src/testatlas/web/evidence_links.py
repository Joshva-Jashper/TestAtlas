"""Owner-operated controls for existing short-lived artifact links."""

from html import escape


def evidence_link_controls(root, *, configured, purged):
    html = (
        f'<details data-evidence-links data-artifact-root="{escape(root, quote=True)}">'
        "<summary>Manage short-lived evidence links</summary>"
        "<p>Anyone holding a link can download this file until expiry or revocation. "
        "Evidence may contain sensitive application data. "
        "Revocation cannot recall downloaded bytes. "
        "Ordinary owner downloads remain available while evidence is retained.</p>"
    )
    if configured and not purged:
        html += (
            '<form data-evidence-issue><label>Link lifetime<select name="lifetime_seconds">'
            '<option value="30">30 seconds</option><option value="60">1 minute</option>'
            '<option value="120" selected>2 minutes</option><option value="300">5 minutes</option>'
            '</select></label><p><label><input type="checkbox" name="share_evidence" required> '
            "I authorize sharing this evidence file through a temporary download link.</label></p>"
            '<button type="submit">Create temporary download link</button></form>'
        )
    else:
        html += (
            "<p>New links unavailable: evidence expired under retention.</p>"
            if purged
            else "<p>New links unavailable: evidence link signing is not configured.</p>"
        )
    return html + (
        "<div data-issued-link hidden><label>Temporary download link"
        '<input data-link-value type="text" readonly autocomplete="off" spellcheck="false">'
        "</label><p data-issued-link-id></p><p data-link-expiry></p>"
        '<button type="button" data-link-copy>Copy link</button> '
        '<button type="button" data-link-clear>Hide link</button></div>'
        '<p role="status" aria-live="polite"></p><h4>Link history</h4>'
        "<p>Metadata only; old download URLs cannot be recovered here. Status does not guarantee "
        "that the signing key or evidence file is still available.</p>"
        '<button type="button" data-link-refresh>Refresh link history</button>'
        '<ul data-link-history></ul><button type="button" data-link-more hidden>'
        "Load older links</button></details>"
    )


SCRIPT = r"""document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("[data-evidence-links]").forEach(panel => {
    const root = panel.dataset.artifactRoot;
    const history = panel.querySelector("[data-link-history]");
    const status = panel.querySelector("[role=status]");
    const result = panel.querySelector("[data-issued-link]");
    const link = panel.querySelector("[data-link-value]");
    const more = panel.querySelector("[data-link-more]");
    const form = panel.querySelector("[data-evidence-issue]");
    let cursor = null, busy = false, loaded = false, generation = 0, timer = null;
    let issuedId = null;
    const clear = () => {
      generation++;
      clearTimeout(timer);
      timer = null;
      issuedId = null;
      link.value = "";
      result.hidden = true;
      if (form) form.elements.share_evidence.checked = false;
    };
    const start = () => {
      if (busy) return false;
      busy = true;
      panel.setAttribute("aria-busy", "true");
      panel.querySelectorAll("button").forEach(button => button.disabled = true);
      return true;
    };
    const finish = () => {
      busy = false;
      panel.removeAttribute("aria-busy");
      panel.querySelectorAll("button").forEach(button => button.disabled = false);
      more.hidden = !cursor;
    };
    async function load(append = false) {
      const response = await fetch(root + "/links" +
        (append && cursor ? "?before=" + encodeURIComponent(cursor) : ""),
        {credentials:"same-origin", cache:"no-store"});
      if (!response.ok) throw new Error("history");
      const data = await response.json();
      if (!append) history.replaceChildren();
      for (const item of data.links) {
        if (!/^[a-f0-9]{32}$/.test(item.link_id) ||
            !["active", "expired", "revoked"].includes(item.status)) throw new Error("history");
        const row = document.createElement("li");
        row.dataset.linkId = item.link_id;
        const label = document.createElement("span");
        const time = seconds => new Date(seconds * 1000).toLocaleString();
        label.textContent = item.link_id + " · " + item.status +
          " · Issued " + time(item.issued_at) +
          " · Expires " + time(item.expires_at) +
          (item.revoked_at === null ? "" : " · Revoked " + time(item.revoked_at));
        row.append(label);
        if (item.status === "active") {
          const button = document.createElement("button");
          button.type = "button";
          button.textContent = "Revoke link";
          button.addEventListener("click", async () => {
            if (!start()) return;
            try {
              const response = await fetch(root + "/links/" + item.link_id + "/revoke",
                {method:"POST", credentials:"same-origin"});
              if (!response.ok) throw new Error("revoke");
              if (issuedId === item.link_id) clear();
              status.textContent = "Link revoked. Previously downloaded bytes cannot be recalled.";
              await load();
            } catch {
              status.textContent =
                "Revocation could not be confirmed. Refresh history before retrying.";
            } finally { finish(); }
          });
          row.append(" ", button);
        }
        history.append(row);
      }
      if (!history.children.length) {
        const empty = document.createElement("li");
        empty.textContent = "No links have been issued for this file.";
        history.append(empty);
      }
      cursor = /^[a-f0-9]{32}$/.test(data.next_before || "") ? data.next_before : null;
      loaded = true;
    }
    async function refresh(append = false) {
      if (!start()) return;
      status.textContent = "Loading link metadata…";
      try { await load(append); status.textContent = "Link history refreshed."; }
      catch { status.textContent = "Link history unavailable. Refresh to retry."; }
      finally { finish(); }
    }
    panel.addEventListener("toggle", () => {
      if (!panel.open) clear();
      else if (!loaded) refresh();
    });
    panel.querySelector("[data-link-refresh]").addEventListener("click", () => refresh());
    more.addEventListener("click", () => refresh(true));
    panel.querySelector("[data-link-clear]").addEventListener("click", () => {
      clear();
      status.textContent =
        "Link hidden here. It remains usable until expiry or revocation.";
    });
    panel.querySelector("[data-link-copy]").addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(link.value);
        status.textContent = "Link copied. Share it only with the intended recipient.";
      } catch {
        link.focus(); link.select();
        status.textContent = "Copy unavailable. Select and copy the link manually.";
      }
    });
    window.addEventListener("pagehide", clear);
    window.addEventListener("pageshow", clear);
    if (form) form.addEventListener("submit", async event => {
      event.preventDefault();
      if (!form.reportValidity() || !start()) return;
      clear();
      const current = generation;
      status.textContent = "Creating a temporary link…";
      let data;
      try {
        const response = await fetch(root + "/link", {method:"POST", credentials:"same-origin",
          headers:{"Content-Type":"application/json"},
          body:JSON.stringify({lifetime_seconds:Number(form.elements.lifetime_seconds.value)})});
        if (!response.ok) throw new Error("issue");
        data = await response.json();
        const expires = Date.parse(data.expires_at);
        if (!/^\/evidence-download#grant=[A-Za-z0-9_.-]+$/.test(data.download_url) ||
            data.download_url.length > 4096 || !/^[a-f0-9]{32}$/.test(data.link_id) ||
            !Number.isFinite(expires)) throw new Error("issue");
        if (current === generation && panel.open) {
          issuedId = data.link_id;
          panel.querySelector("[data-issued-link-id]").textContent = "Link ID: " + issuedId;
          link.value = location.origin + data.download_url;
          panel.querySelector("[data-link-expiry]").textContent =
            "Expires " + new Date(expires).toLocaleString();
          result.hidden = false;
          timer = setTimeout(() => {
            clear();
            status.textContent =
              "Displayed link expired. Refresh history for current status.";
          }, Math.max(0, Math.min(expires - Date.now(), 300000)));
          status.textContent =
            "Link created. Its URL is shown only until hidden or this page changes.";
        } else {
          status.textContent =
            "Link request finished. Refresh history before creating another link.";
        }
        try { await load(); }
        catch { status.textContent += " History refresh failed; use Refresh link history."; }
      } catch {
        status.textContent =
          "Link creation could not be confirmed. Refresh history before retrying.";
      } finally {
        if (data) data.download_url = "";
        finish();
      }
    });
  });
});
"""
