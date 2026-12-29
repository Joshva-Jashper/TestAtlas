"""Owner-confirmed storage policy editing through the existing revision-checked API."""

from testatlas.services.evidence_storage import MAX_EVIDENCE_LIMIT_BYTES, MIN_EVIDENCE_LIMIT_BYTES
from testatlas.web.workspace import document, metrics


def size_label(value):
    for divisor, label in ((1024**4, "TiB"), (1024**3, "GiB"), (1024**2, "MiB")):
        if value >= divisor:
            return f"{value / divisor:.2f} {label}"
    return f"{value:,} bytes"


def storage_page(capacity):
    full = capacity.available_bytes == 0
    state = "Evidence capacity needs attention" if full else "Evidence capacity available"
    body = (
        '<header class="page-heading"><div><div class="eyebrow">Workspace capacity</div>'
        '<h1>Evidence storage</h1><p class="lede">Review usage and explicitly change the '
        "shared evidence limit. Changing a limit never deletes saved files.</p></div>"
        '<button type="button" class="secondary" data-refresh>Refresh status</button></header>'
        + metrics(
            (
                ("Used", size_label(capacity.used_bytes), f"{capacity.used_bytes:,} bytes"),
                ("Limit", size_label(capacity.limit_bytes), f"{capacity.limit_bytes:,} bytes"),
                (
                    "Available",
                    size_label(capacity.available_bytes),
                    f"{capacity.available_bytes:,} bytes",
                ),
                ("Evidence files", capacity.artifact_count, "Actual stored artifacts"),
            )
        )
        + f'<section class="panel"><h2>{state}</h2>'
        "<p>The limit applies to all saved evidence in this workspace. Lowering it below "
        "current usage retains existing evidence and can block new result bundles. "
        "Current jobs and later writes recheck storage capacity.</p>"
        f'<form data-storage-policy data-revision="{capacity.revision}">'
        '<label for="storage-limit">Evidence storage limit (bytes)</label>'
        f'<input id="storage-limit" name="limit_bytes" type="number" required step="1" '
        f'min="{MIN_EVIDENCE_LIMIT_BYTES}" max="{MAX_EVIDENCE_LIMIT_BYTES}" '
        f'value="{capacity.limit_bytes}" aria-describedby="storage-help">'
        '<p class="help" id="storage-help">Allowed range: 1 MiB to 1 TiB. '
        "The field uses exact bytes; presets only fill the field.</p>"
        '<div class="storage-presets" role="group" aria-label="Limit presets">'
        '<button type="button" class="secondary" data-quota-preset="104857600">Use 100 MiB</button>'
        '<button type="button" class="secondary" data-quota-preset="1073741824">Use 1 GiB</button>'
        '<button type="button" class="secondary" data-quota-preset="10737418240">'
        "Use 10 GiB</button>"
        '</div><p><label><input type="checkbox" name="reviewed" required> '
        "I reviewed current usage and authorize changing the workspace evidence limit."
        '</label></p><button type="submit">Apply storage limit</button>'
        f'<p class="help">Policy revision: <span data-storage-revision>{capacity.revision}</span>. '
        "An update from another session requires a refresh before retrying.</p>"
        '<p role="status" aria-live="polite"></p></form></section>'
        '<section class="panel"><h2>Retention and recovery</h2>'
        "<p>This page does not purge files, reset worker locks or cancel runs. "
        "Use the reviewed retention procedure to remove eligible evidence; review "
        "backup retention separately. Expired evidence keeps its outcome metadata.</p>"
        "<p>Capacity is a current observation. It does not guarantee worker readiness or "
        "that another result bundle will fit.</p><p>"
        '<a href="/dashboard/workers#diagnostics">Review workspace diagnostics</a> · '
        '<a href="/api/v1/evidence-storage">Inspect private storage JSON</a> · '
        '<a href="/dashboard/guide#workers">Worker and recovery guidance</a></p></section>'
    )
    return document("Evidence storage", body, active="storage")


SCRIPT = r"""document.addEventListener("DOMContentLoaded", () => {
  const form = document.querySelector("[data-storage-policy]");
  if (!form) return;
  // Handle missing consent inline: Firefox's native checkbox validation popup can
  // consume the next click on a preset. Keep required semantics and numeric validation.
  form.noValidate = true;
  const limit = form.elements.limit_bytes;
  const reviewed = form.elements.reviewed;
  const status = form.querySelector("[role=status]");
  const controls = [...form.querySelectorAll("input,button")];
  let busy = false, stale = false;
  const clearReview = () => { reviewed.checked = false; };
  clearReview();
  window.addEventListener("pageshow", clearReview);
  window.addEventListener("pagehide", clearReview);
  const edited = () => { reviewed.checked = false; status.textContent = ""; };
  limit.addEventListener("input", edited);
  form.querySelectorAll("[data-quota-preset]").forEach(button => {
    button.addEventListener("click", () => {
      limit.value = button.dataset.quotaPreset;
      edited();
    });
  });
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (busy || stale) return;
    if (!reviewed.checked) {
      status.textContent = "Review current usage and authorize the change before applying.";
      reviewed.focus();
      return;
    }
    if (!form.reportValidity()) return;
    reviewed.checked = false;
    const revision = Number(form.dataset.revision);
    const value = Number(limit.value);
    if (!Number.isSafeInteger(revision) || revision < 0 || !Number.isSafeInteger(value)) {
      status.textContent =
        "This policy cannot be edited safely in this browser. Use the owner API.";
      return;
    }
    busy = true;
    controls.forEach(control => control.disabled = true);
    form.setAttribute("aria-busy", "true");
    status.textContent = "Applying the reviewed storage limit…";
    try {
      const response = await fetch("/api/v1/evidence-storage", {
        method:"POST", credentials:"same-origin", headers:{"Content-Type":"application/json"},
        body:JSON.stringify({limit_bytes:value, expected_revision:revision})});
      if (response.status === 409) {
        stale = true;
        status.textContent = "Policy changed elsewhere. Use Refresh status before applying again.";
        return;
      }
      if (!response.ok) throw new Error("update");
      location.reload();
    } catch {
      status.textContent = "Storage update could not be confirmed. Refresh status before retrying.";
    } finally {
      busy = false;
      form.removeAttribute("aria-busy");
      if (!stale) controls.forEach(control => control.disabled = false);
    }
  });
});
"""
