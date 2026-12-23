"""Attempt-scoped evidence inventory and explicit retention labels."""

from html import escape

from testatlas.web.evidence_links import evidence_link_controls


def artifact_links(links, *, purged=False):
    return " ".join(
        f"{escape(link.path)} — expired under retention"
        if purged
        else f'<a href="{escape(link.url, quote=True)}">{escape(link.path)}</a>'
        for link in links
    )


def evidence_inventory(attempt, *, configured=False, purged=False):
    html = "<div data-evidence-inventory><h3>Saved evidence files</h3>"
    if purged:
        html += (
            '<p role="status">Evidence files expired under retention. '
            "Test outcomes and artifact hashes remain available.</p>"
        )
    else:
        html += (
            "<p>Saved metadata is not a fresh integrity check. "
            "Authenticated downloads verify available bytes.</p>"
        )
    if not attempt.artifacts:
        return html + "<p>No evidence files were recorded for this attempt.</p></div>"
    html += '<ul class="artifact-list">'
    for artifact in attempt.artifacts:
        root = (
            f"/api/v1/runs/{attempt.run_id}/executions/{attempt.attempt_id}/artifacts/"
            f"{artifact.artifact_id}"
        )
        label = escape(artifact.relative_path)
        html += (
            f"<li>{label} — expired"
            if purged
            else f'<li><a href="{root}">{label}</a> ({artifact.size_bytes} bytes)'
        )
        html += (
            f"<details><summary>Saved file metadata</summary><dl>"
            f"<dt>Original size</dt><dd>{artifact.size_bytes} bytes</dd>"
            f"<dt>Media type</dt><dd>{escape(artifact.media_type)}</dd>"
            f"<dt>SHA-256</dt><dd>{artifact.sha256}</dd></dl></details>"
        )
        html += evidence_link_controls(root, configured=configured, purged=purged) + "</li>"
    return html + "</ul><p>Artifacts can contain sensitive application data.</p></div>"
