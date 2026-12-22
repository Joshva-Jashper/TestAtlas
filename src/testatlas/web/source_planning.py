"""Source review UI. No credentials are rendered back into the page."""

import json
from html import escape

from testatlas.services.test_compilation import compilation_preview

SCRIPT = r"""document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("[data-failure-ai]").forEach(form => {
    form.addEventListener("submit", async event => {
      event.preventDefault();
      if (!form.reportValidity()) return;
      const button = form.querySelector("button");
      const status = form.querySelector("[role=status]");
      const input = form.elements.api_key;
      const payload = {provider: form.elements.provider.value, model: form.elements.model.value,
        api_key: input.value, api_format: form.elements.api_format.value,
        share_evidence_with_ai: form.elements.share_evidence_with_ai.checked,
        report_digest: form.dataset.reportDigest};
      input.value = "";
      button.disabled = true;
      status.textContent = "Prioritizing unconfirmed investigation options...";
      try {
        const response = await fetch("/api/v1/runs/" + form.dataset.failureAi + "/executions/" +
          form.dataset.attemptId + "/explanation/ai", {method: "POST", credentials: "same-origin",
            headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload)});
        payload.api_key = "";
        if (!response.ok) throw new Error("Prioritization failed. Refresh or check the model.");
        location.reload();
      } catch (error) {
        status.textContent = error.message;
        button.disabled = false;
      } finally { payload.api_key = ""; }
    });
  });
  document.querySelectorAll("[data-browser-plan]").forEach(form => {
    form.addEventListener("submit", async event => {
      event.preventDefault();
      const button = form.querySelector("button");
      const access = window.testatlasTakePrivateAccess();
      if (access === null) return;
      const isPrivate = Boolean(access.github_token);
      const paths = form.elements.paths.value.split(",").map(v => v.trim()).filter(Boolean);
      const selection = {paths: paths.length ? paths : ["/"]};
      const payload = isPrivate ? {...access, selection} : selection;
      button.disabled = true;
      try {
        const response = await fetch("/api/v1/runs/" + form.dataset.browserPlan +
          (isPrivate ? "/private-browser-discovery" : "/browser-discovery"),
          {method: "POST", credentials: "same-origin",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify(payload)});
        const result = await response.json();
        if (!response.ok) {
          const runId = result.detail?.run_id;
          if (isPrivate && response.status === 409 && typeof runId === "string" &&
              /^[a-f0-9]{8}-([a-f0-9]{4}-){3}[a-f0-9]{12}$/.test(runId)) {
            const status = form.querySelector("[role=status]");
            status.textContent = "Worker busy. Inspection draft saved: ";
            const link = document.createElement("a");
            link.href = "/dashboard/runs/" + runId;
            link.textContent = "Open saved inspection and retry with a fresh token";
            status.append(link);
            button.disabled = false;
            return;
          }
          throw new Error("Discovery request failed. Check paths, setup, access and worker state.");
        }
        const plan = isPrivate ? result.plan : result;
        location.assign("/dashboard/runs/" + encodeURIComponent(plan.run_id));
      } catch (error) {
        form.querySelector("[role=status]").textContent =
          "Discovery request failed. Check paths, setup, access and worker state.";
        button.disabled = false;
      } finally { access.github_token = ""; payload.github_token = ""; }
    });
  });
  const importButton = document.querySelector("[data-browser-import]");
  if (importButton) importButton.addEventListener("click", async () => {
    importButton.disabled = true;
    try {
      const response = await fetch("/api/v1/runs/" + importButton.dataset.browserImport +
        "/browser-candidates", {method: "POST", credentials: "same-origin",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({attempt_id: importButton.dataset.attemptId})});
      if (!response.ok) throw new Error("Browser evidence is unavailable or failed validation.");
      location.reload();
    } catch (error) {
      importButton.parentElement.querySelector("[role=status]").textContent = error.message;
      importButton.disabled = false;
    }
  });
  const controls = document.querySelector("[data-execution-run]");
  if (controls) {
    const executionRoot = "/api/v1/runs/" + controls.dataset.executionRun;
    controls.querySelectorAll("button[data-execution-action]").forEach(button => {
      button.addEventListener("click", async () => {
        const fields = [...controls.querySelectorAll(
          "input[data-secret-ref],input[data-api-bearer]")];
        const payload = {allow_test_credentials: true, values: {}, api_bearer: {}};
        let useCredentials = false;
        if (button.dataset.executionAction === "start") {
          useCredentials = fields.some(input => input.required || input.value);
          if (useCredentials) {
            controls.querySelector("[data-test-credentials]").open = true;
            if (fields.some(input => !input.reportValidity()) ||
                !controls.querySelector("[data-allow-test-credentials]").reportValidity()) return;
          }
        }
        const cancel = button.dataset.executionAction === "cancel";
        const access = cancel ? {} : window.testatlasTakePrivateAccess();
        if (access === null) return;
        if (useCredentials) {
            fields.forEach(input => {
              if (input.dataset.secretRef) payload.values[input.dataset.secretRef] = input.value;
              else if (input.value) payload.api_bearer[input.dataset.apiBearer] = input.value;
              input.value = "";
            });
        }
        const requestPayload = access.github_token ? {...access,
          ...(useCredentials ? {test_credentials: payload} : {})} : payload;
        button.disabled = true;
        try {
          const suffix = cancel ? "/cancel" : "";
          const response = await fetch(executionRoot +
            (access.github_token ? "/private-executions" : "/executions") + suffix,
            {method: "POST", credentials: "same-origin",
              ...((useCredentials || access.github_token) ? {
                 headers: {"Content-Type": "application/json"},
                 body: JSON.stringify(requestPayload)} : {})});
          if (!response.ok) throw new Error("Execution request failed. Refresh to check state.");
          location.reload();
        } catch (error) {
          controls.querySelector("[role=status]").textContent =
            "Execution request failed. Check access or refresh to check state.";
          button.disabled = false;
        } finally {
          access.github_token = "";
          requestPayload.github_token = "";
          Object.keys(payload.values).forEach(key => delete payload.values[key]);
          Object.keys(payload.api_bearer).forEach(key => delete payload.api_bearer[key]);
        }
      });
    });
  }
  const queue = document.querySelector("[data-queue-run]");
  if (queue) {
    const jobsRoot = "/api/v1/runs/" + queue.dataset.queueRun + "/jobs";
    queue.querySelectorAll("[data-queue-action]").forEach(button => {
      button.addEventListener("click", async () => {
        button.disabled = true;
        try {
          const suffix = button.dataset.queueAction === "cancel" ?
            "/" + button.dataset.jobId + "/cancel" : "";
          const response = await fetch(jobsRoot + suffix,
            {method: "POST", credentials: "same-origin"});
          if (!response.ok) throw new Error("Queue request failed. Refresh to check state.");
          location.reload();
        } catch (error) {
          queue.querySelector("[role=status]").textContent = error.message;
          button.disabled = false;
        }
      });
    });
  }
  const panel = document.querySelector("[data-source-run]");
  if (!panel) return;
  const root = "/api/v1/runs/" + panel.dataset.sourceRun;
  const status = panel.querySelector("[role=status]");
  const analyze = panel.querySelector("[data-analyze-source]");
  analyze.addEventListener("click", async () => {
    const access = window.testatlasTakePrivateAccess();
    if (access === null) return;
    analyze.disabled = true;
    status.textContent = "Reading a bounded set of files at this run's commit...";
    try {
      const response = await fetch(root + (access.github_token ? "/private-analysis" : "/analysis"),
        {method: "POST", credentials: "same-origin", ...(access.github_token ? {
          headers:{"Content-Type":"application/json"}, body:JSON.stringify(access)} : {})});
      if (!response.ok) throw new Error("Analysis failed. Review the API response.");
      location.reload();
    } catch (error) {
      status.textContent = "Analysis failed. Check repository access and try again.";
      analyze.disabled = false;
    } finally { access.github_token = ""; }
  });
  const compileForm = panel.querySelector("[data-compile-form]");
  if (compileForm) compileForm.addEventListener("submit", async event => {
    event.preventDefault();
    if (!compileForm.reportValidity()) return;
    const selected = [...compileForm.querySelectorAll("[name=case_select]:checked")];
    if (!selected.length) { status.textContent = "Select at least one supported test."; return; }
    const button = compileForm.querySelector("button");
    button.disabled = true;
    try {
      const response = await fetch(root + "/compile", {method: "POST", credentials: "same-origin",
        headers: {"Content-Type": "application/json"}, body: JSON.stringify({
          analysis_id: compileForm.dataset.analysisId,
          proposal_digest: compileForm.dataset.proposalDigest,
          case_ids: selected.map(input => input.value), reviewed: true})});
      if (!response.ok) throw new Error("Compilation failed. Refresh and review supported tests.");
      const plan = await response.json();
      location.assign("/dashboard/runs/" + encodeURIComponent(plan.run_id));
    } catch (error) { status.textContent = error.message; button.disabled = false; }
  });
  const form = panel.querySelector("[data-model-form]");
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
        '<form data-model-form autocomplete="off"><label>Provider <select name="provider">'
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
    if proposals is not None and proposals.analysis_id == analysis.analysis_id:
        preview = compilation_preview(analysis, proposals)
        html += (
            "<h3>Compile reviewed tests</h3><p>Select supported source-backed checks. "
            "Inferred input tests use assumptions. "
            "Creating a new run preserves this source plan and does not start execution.</p>"
            f'<form data-compile-form data-analysis-id="{analysis.analysis_id}" '
            f'data-proposal-digest="{preview["proposal_digest"]}">'
        )
        for item in preview["cases"]:
            if item["supported"]:
                test = item["test"]
                html += (
                    '<p><label><input type="checkbox" name="case_select" '
                    f'value="{escape(item["case_id"], quote=True)}"> '
                    f"{escape(test['title'])} — HTTP {test['expected_http_status']} "
                    f"({test['expectation_basis']})</label></p>"
                )
                if test.get("path_params"):
                    html += (
                        "<p>Synthetic path inputs: review whether the resource exists.</p>"
                        "<pre>" + escape(json.dumps(test["path_params"], indent=2)) + "</pre>"
                        "<p>Request path: " + escape(test["path"]) + "</p>"
                    )
                if test.get("header_params"):
                    html += (
                        "<p>Synthetic header inputs: review their business validity "
                        "before execution.</p>"
                        "<pre>" + escape(json.dumps(test["header_params"], indent=2)) + "</pre>"
                    )
                if test.get("query_params"):
                    html += (
                        "<p>Synthetic query inputs: review their business validity "
                        "before execution.</p>"
                        "<pre>" + escape(json.dumps(test["query_params"], indent=2)) + "</pre>"
                    )
                if test["ui_flow"] is not None:
                    html += "<pre>" + escape(json.dumps(test["ui_flow"], indent=2)) + "</pre>"
                    html += (
                        "<p>Synthetic public test data only. Interactions can change application "
                        "state; screenshots and traces may contain entered values. "
                        "For authenticated tests, use named credential references and supply "
                        "values "
                        "separately at execution; raw captures are omitted for that execution.</p>"
                    )
                elif test.get("api_workflow") is not None:
                    html += "<pre>" + escape(json.dumps(test["api_workflow"], indent=2)) + "</pre>"
                    html += (
                        "<p>Mutates disposable test data. "
                        "Review every request and cleanup expectation.</p>"
                    )
                elif test["response_shape"] is not None:
                    html += (
                        "<pre>" + escape(json.dumps(test["response_shape"], indent=2)) + "</pre>"
                    )
                else:
                    html += "<p>Status-only check; response body is not covered.</p>"
                if test.get("requires_bearer"):
                    html += "<p>Requires a bearer token supplied separately at execution.</p>"
            else:
                html += f"<p>{escape(item['case_id'])}: {escape(item['reason'])}</p>"
        html += (
            '<p><label><input type="checkbox" name="reviewed" required> '
            "I reviewed these assertions, server paths, payloads, mutation/cleanup side effects "
            "and application state."
            '</label></p><button type="submit">Create executable test run</button></form>'
        )
    return html + "</section>"
