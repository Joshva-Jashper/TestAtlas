"""Same-origin dashboard interactions, with no browser credential persistence."""

from testatlas.web.evidence_links import SCRIPT as EVIDENCE_SCRIPT
from testatlas.web.evidence_storage import SCRIPT as STORAGE_SCRIPT
from testatlas.web.private_access import SCRIPT as PRIVATE_ACCESS_SCRIPT
from testatlas.web.report_download import SCRIPT as REPORT_DOWNLOAD_SCRIPT

SCRIPT = (
    PRIVATE_ACCESS_SCRIPT
    + EVIDENCE_SCRIPT
    + STORAGE_SCRIPT
    + REPORT_DOWNLOAD_SCRIPT
    + r"""document.addEventListener("DOMContentLoaded", () => {
  const intake = document.querySelector("[data-repository-intake]");
  if (intake) {
    const visibility = intake.elements.repository_access;
    const fields = intake.querySelector("[data-private-access]");
    const updateAccess = () => {
      clearPrivateAccess();
      fields.disabled = visibility.value !== "private";
      fields.hidden = fields.disabled;
    };
    visibility.addEventListener("change", updateAccess);
    updateAccess();
  }
  if (intake) intake.addEventListener("submit", async event => {
    event.preventDefault();
    if (!intake.reportValidity()) return;
    const access = window.testatlasTakePrivateAccess();
    if (access === null) return;
    const isPrivate = intake.elements.repository_access.value === "private";
    const payload = {repository_url:intake.elements.repository_url.value.trim(), ...access};
    const button = intake.querySelector("button");
    const status = intake.querySelector("[role=status]");
    button.disabled = true;
    intake.setAttribute("aria-busy", "true");
    status.textContent = "Reading repository metadata and pinning a commit…";
    try {
      const response = await fetch(isPrivate ? "/api/v1/private-repositories/runs" : "/api/v1/runs",
        {method:"POST", credentials:"same-origin",
        headers:{"Content-Type":"application/json"},
        body:JSON.stringify(payload)});
      const result = await response.json();
      if (!response.ok) {
        const message = !isPrivate && typeof result.detail === "string" ? result.detail :
          "Check the repository URL, visibility and access token, then try again.";
        throw new Error(message);
      }
      location.assign("/dashboard/runs/" + encodeURIComponent(result.run_id));
    } catch (error) {
      status.textContent = isPrivate ?
        "Private repository request failed. Check access and try again." :
        (error.message || "Repository analysis failed. Please try again.");
      button.disabled = false;
    } finally { payload.github_token = ""; intake.removeAttribute("aria-busy"); }
  });
  function filterRows(rows, search, select, kindKey, empty) {
    if (!search || !select) return;
    const apply = () => {
      const term = search.value.trim().toLowerCase();
      let visible = 0;
      rows.forEach(row => {
        const match = row.textContent.toLowerCase().includes(term) &&
          (select.value === "all" || row.dataset[kindKey] === select.value);
        row.hidden = !match;
        if (match) visible++;
      });
      if (empty) empty.hidden = visible > 0;
    };
    search.addEventListener("input", apply);
    select.addEventListener("change", apply);
    apply();
  }
  filterRows([...document.querySelectorAll("[data-run-row]")],
    document.querySelector("[data-run-search]"), document.querySelector("[data-run-status]"),
    "status", document.querySelector("[data-run-empty]"));
  filterRows([...document.querySelectorAll("[data-inventory-row]")],
    document.querySelector("[data-module-search]"), document.querySelector("[data-module-kind]"),
    "kind", document.querySelector("[data-module-empty]"));
  document.querySelectorAll("time[data-local-time]").forEach(time => {
    const value = new Date(time.dateTime);
    if (!Number.isNaN(value.getTime())) {
      time.title = time.dateTime;
      time.textContent = value.toLocaleString(undefined, {dateStyle:"medium",timeStyle:"short"});
    }
  });
  document.querySelectorAll("[data-preflight-run]").forEach(panel => {
    panel.querySelectorAll("[data-preflight-action]").forEach(button => {
      button.addEventListener("click", async () => {
        const cancel = button.dataset.preflightAction === "cancel";
        const access = cancel ? {} : window.testatlasTakePrivateAccess();
        if (access === null) return;
        button.disabled = true;
        try {
          const suffix = cancel ? "/cancel" : "";
          const response = await fetch("/api/v1/runs/" + panel.dataset.preflightRun +
            (access.github_token ? "/private-preflight" : "/preflight") + suffix,
            {method:"POST", credentials:"same-origin", ...(access.github_token ? {
              headers:{"Content-Type":"application/json"}, body:JSON.stringify(access)} : {})});
          if (!response.ok) throw new Error("Setup request failed. Refresh to check worker state.");
          location.reload();
        } catch (error) {
          panel.querySelector("[role=status]").textContent =
            "Setup request failed. Check access or refresh to check worker state.";
          button.disabled = false;
        } finally { access.github_token = ""; }
      });
    });
  });
  const refresh = () => {
    const editing = document.querySelector(
      "button:disabled,[aria-busy=true],[data-issued-link]:not([hidden])") ||
      document.activeElement?.matches("input,select,textarea,button,a,summary,[tabindex]") ||
      [...document.querySelectorAll("input[type=password]")].some(input => input.value);
    if (editing) { setTimeout(refresh, 3000); return; }
    location.reload();
  };
  if (document.querySelector('[data-active="true"],[data-pending="true"],[data-worker-poll]')) {
    setTimeout(refresh, 5000);
  }
  document.querySelectorAll("[data-refresh]").forEach(button =>
    button.addEventListener("click", () => location.reload()));
  document.querySelectorAll("[data-worker-job]").forEach(button => {
    button.addEventListener("click", async () => {
      button.disabled = true;
      try {
        const response = await fetch("/api/v1/runs/" + button.dataset.workerRun + "/jobs/" +
          button.dataset.workerJob + "/cancel", {method:"POST", credentials:"same-origin"});
        if (!response.ok) throw new Error("Cancellation request failed. Refresh to check state.");
        location.reload();
      } catch (error) {
        button.closest("section").querySelector("[role=status]").textContent = error.message;
        button.disabled = false;
      }
    });
  });
  const more = document.querySelector("[data-history-more]");
  if (more) more.addEventListener("click", async () => {
    const requestedFocus = document.activeElement === more;
    const mayMoveFocus = () => requestedFocus &&
      (document.activeElement === more || document.activeElement === document.body);
    let failed = false;
    more.disabled = true;
    const status = document.querySelector("[data-history-status]");
    status.textContent = "Loading older executions…";
    try {
      const response = await fetch("/api/v1/runs/" + more.dataset.historyMore +
        "/executions?before=" + encodeURIComponent(more.dataset.before),
        {credentials:"same-origin", cache:"no-store"});
      if (!response.ok) throw new Error("history");
      const result = await response.json();
      const uuid = value => typeof value === "string" &&
        /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(value);
      if (!Array.isArray(result.items) || result.items.length > 20 ||
          (result.next_before !== null && !uuid(result.next_before))) throw new Error("history");
      const list = document.querySelector("[data-history-items]");
      const known = new Set([...list.querySelectorAll("li > a:first-child")]
        .map(a => a.textContent));
      const fragment = document.createDocumentFragment();
      let firstLink = null;
      result.items.forEach(item => {
        const execution = item.execution;
        if (!uuid(execution.attempt_id) || execution.run_id !== more.dataset.historyMore ||
            known.has(execution.attempt_id) ||
            !["running","succeeded","failed","blocked","cancelled","timed_out"].includes(
              execution.status)) throw new Error("history");
        known.add(execution.attempt_id);
        const li = document.createElement("li");
        const link = document.createElement("a");
        link.href = "/dashboard/runs/" + more.dataset.historyMore + "/executions/" +
          execution.attempt_id;
        link.textContent = execution.attempt_id;
        li.append(link, " · " + execution.status);
        fragment.append(li);
        if (!firstLink) firstLink = link;
      });
      if (result.next_before !== null &&
          result.next_before !== result.items.at(-1)?.execution.attempt_id) {
        throw new Error("history");
      }
      list.append(fragment);
      more.dataset.before = result.next_before || "";
      more.hidden = !result.next_before;
      status.textContent = result.items.length ?
        "Older executions loaded." : "No older executions.";
      if (mayMoveFocus()) {
        if (firstLink) firstLink.focus();
        else { status.tabIndex = -1; status.focus(); }
      }
    } catch {
      failed = true;
      status.textContent = "Older executions could not be loaded. Try again or refresh.";
    } finally {
      more.disabled = false;
      if (failed && mayMoveFocus()) more.focus();
    }
  });
  const picker = document.querySelector("[data-baseline-picker]");
  if (picker) {
    const runs = picker.querySelector("[data-baseline-run]");
    const attempts = picker.querySelector("[data-baseline-attempt]");
    const option = (value, text) => {
      const node = document.createElement("option");
      node.value = value; node.textContent = text; return node;
    };
    let sequence = 0;
    runs.addEventListener("change", async () => {
      const requestId = ++sequence;
      attempts.replaceChildren(option("", "Loading executions…"));
      attempts.disabled = true;
      if (!runs.value) {
        attempts.replaceChildren(option("", "Choose a run first"));
        return;
      }
      picker.elements.baseline_run_id.value = runs.value;
      picker.elements.baseline_attempt_id.value = "";
      try {
        const response = await fetch("/api/v1/runs/" + encodeURIComponent(runs.value) +
          "/executions", {credentials:"same-origin"});
        if (!response.ok) throw new Error("Could not load executions. Paste exact IDs below.");
        const result = await response.json();
        if (requestId !== sequence) return;
        const eligible = result.items.filter(item => item.execution.status !== "running" &&
          item.execution.attempt_id !== picker.dataset.currentAttempt);
        attempts.replaceChildren(option("", eligible.length ?
          "Choose an execution" : "No eligible executions in this page"));
        eligible.forEach(item => attempts.append(option(item.execution.attempt_id,
          item.execution.status + " · " + new Date(item.execution.started_at).toLocaleString() +
          " · " + item.execution.attempt_id.slice(0,8))));
      } catch (error) {
        if (requestId === sequence) attempts.replaceChildren(option("", error.message));
      } finally { if (requestId === sequence) attempts.disabled = false; }
    });
    attempts.addEventListener("change", () => {
      picker.elements.baseline_attempt_id.value = attempts.value;
    });
    fetch("/api/v1/runs", {credentials:"same-origin"}).then(response => {
      if (!response.ok) throw new Error("Run list unavailable");
      return response.json();
    }).then(plans => {
      plans.filter(plan => plan.inventory.repository === picker.dataset.repository &&
        plan.suite_kind !== "discovery").forEach(plan => runs.append(option(plan.run_id,
          plan.suite_kind + " · " + plan.inventory.commit_sha.slice(0,8) +
          " · " + plan.run_id.slice(0,8))));
    }).catch(() => runs.replaceChildren(option("", "Paste exact IDs below")));
  }
});"""
)
