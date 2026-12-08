"""Source review UI. No credentials are rendered back into the page."""

from html import escape

SCRIPT = r"""document.addEventListener("DOMContentLoaded", () => {
  const panel = document.querySelector("[data-source-run]");
  if (!panel) return;
  const root = "/api/v1/runs/" + panel.dataset.sourceRun;
  const status = panel.querySelector("[role=status]");
  const analyze = panel.querySelector("[data-analyze-source]");
  analyze.addEventListener("click", async () => {
    analyze.disabled = true;
    status.textContent = "Reading a bounded set of files at this run's commit...";
    try {
      const response = await fetch(root + "/analysis",
        {method: "POST", credentials: "same-origin"});
      if (!response.ok) throw new Error("Analysis failed. Review the API response.");
      location.reload();
    } catch (error) { status.textContent = error.message; analyze.disabled = false; }
  });
  const form = panel.querySelector("form");
  if (!form) return;
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (!form.reportValidity()) return;
    const button = form.querySelector("button");
    const input = form.elements.api_key;
    const payload = {provider: form.elements.provider.value, model: form.elements.model.value,
      api_key: input.value, api_format: form.elements.api_format.value,
      share_source_with_ai: form.elements.share_source_with_ai.checked};
    input.value = "";
    button.disabled = true;
    status.textContent = "Generating reviewable proposals with your selected provider...";
    try {
      const response = await fetch(root + "/candidates", {
        method: "POST", credentials: "same-origin",
        headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload)});
      payload.api_key = "";
      if (!response.ok) throw new Error("Planning failed. Check the key and model capabilities.");
      location.reload();
    } catch (error) { status.textContent = error.message; button.disabled = false; }
    finally { payload.api_key = ""; }
  });
});"""


def render_source_panel(plan, analysis, proposals, providers):
    html = (
        f'<section class="panel" data-source-run="{plan.run_id}">'
        "<h2>Source-backed test planning</h2>"
        "<p>Read selected code and API contracts, review the evidence, then optionally send it "
        "to your AI provider. These proposals do not execute tests.</p>"
        '<button type="button" data-analyze-source>Analyze source at this commit</button>'
        '<p role="status" aria-live="polite"></p>'
    )
    if analysis is None:
        return html + "</section>"
    html += (
        f"<p>{len(analysis.selected_files)} selected files; "
        f"{analysis.omitted_file_count} eligible files omitted by the selection budget. "
        f"{len(analysis.facts)} static facts.</p><ul>"
    )
    html += "".join(f"<li>{escape(warning)}</li>" for warning in analysis.warnings) + "</ul>"
    for item in analysis.evidence:
        html += (
            f"<details><summary>{escape(item.source_path)} — {escape(item.locator)}</summary>"
            f'<p><a href="{escape(item.source_url, quote=True)}">View pinned source</a> · '
            f"{item.kind} · redacted: {str(item.redacted).lower()}</p>"
            f'<pre style="white-space:pre-wrap">{escape(item.excerpt)}</pre></details>'
        )
    html += (
        "<h3>Bring your own model</h3><p>Use the exact model ID from your provider. "
        "The model must support structured output. Keys are used for this request only; "
        "they are not saved. Review excerpts for sensitive data before sharing.</p>"
        '<form autocomplete="off"><label>Provider <select name="provider">'
    )
    html += "".join(f'<option value="{escape(name)}">{escape(name)}</option>' for name in providers)
    html += (
        '</select></label> <label>Model ID <input name="model" required maxlength="200"></label> '
        '<label>API format <select name="api_format"><option '
        'value="default">Provider default</option>'
        '<option value="chat">OpenAI-compatible Chat</option>'
        '<option value="responses">OpenAI-compatible Responses</option></select></label> '
        '<label>API key <input name="api_key" type="password" autocomplete="off" required></label> '
        '<p><label><input name="share_source_with_ai" type="checkbox" required> '
        "Send the displayed bounded source evidence and facts to my selected "
        "AI provider.</label></p>"
        '<button type="submit">Generate reviewable test proposals</button></form>'
    )
    if proposals is not None and proposals.analysis_id == analysis.analysis_id:
        html += (
            f"<h3>Proposed tests ({len(proposals.proposals)})</h3><p>Provider: "
            f"{escape(proposals.provider)} · Model: {escape(proposals.model)}. "
            "Proposals require review and are not included in executed-test counts.</p>"
        )
        evidence = {item.evidence_id: item for item in analysis.evidence}
        for case in proposals.proposals:
            html += (
                f"<details><summary>{escape(case.goal)} — {case.expectation_basis}</summary>"
                f"<p>{escape(case.expected_behavior)}</p><ol>"
            )
            html += "".join(f"<li>{escape(step)}</li>" for step in case.steps) + "</ol><ul>"
            html += (
                "".join(f"<li>{escape(value)}</li>" for value in case.setup_assumptions) + "</ul>"
            )
            for ref in case.evidence_ids:
                item = evidence[ref]
                html += f"<p>Evidence: {escape(item.source_path)} — {escape(item.locator)}</p>"
            html += "</details>"
    return html + "</section>"
