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
    const status = picker.querySelector("[data-baseline-status]");
    const options = picker.querySelector("[data-baseline-options]");
    const runId = picker.elements.baseline_run_id;
    const attemptId = picker.elements.baseline_attempt_id;
    const uuid = value => typeof value === "string" &&
      /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(value);
    const option = (value, text) => {
      const node = document.createElement("option");
      node.value = value; node.textContent = text; return node;
    };
    const resetAttempts = text => {
      attempts.replaceChildren(option("", text));
      attempts.disabled = true;
    };
    let sequence = 0;
    runs.addEventListener("change", async () => {
      const requestId = ++sequence;
      const selected = runs.value;
      runId.value = selected;
      attemptId.value = "";
      resetAttempts(selected ? "Loading executions…" : "Choose a run first");
      options.setAttribute("aria-busy", String(Boolean(selected)));
      status.textContent = selected ? "Loading saved executions…" :
        "Saved baseline cleared. Choose a run or enter exact IDs below.";
      if (!selected) return;
      try {
        const response = await fetch("/api/v1/runs/" + encodeURIComponent(selected) +
          "/executions", {credentials:"same-origin", cache:"no-store"});
        if (!response.ok) throw new Error("baseline");
        const result = await response.json();
        if (requestId !== sequence) return;
        if (!Array.isArray(result.items) || result.items.length > 20 ||
            (result.next_before !== null && !uuid(result.next_before))) throw new Error("baseline");
        const known = new Set();
        const eligible = [];
        result.items.forEach(item => {
          const execution = item.execution;
          if (!execution || !uuid(execution.attempt_id) || execution.run_id !== selected ||
              known.has(execution.attempt_id) ||
              !["running","succeeded","failed","blocked","cancelled","timed_out"].includes(
                execution.status) || typeof execution.started_at !== "string" ||
              execution.started_at.length > 64 ||
              !Number.isFinite(new Date(execution.started_at).getTime())) {
            throw new Error("baseline");
          }
          known.add(execution.attempt_id);
          if (execution.status !== "running" &&
              execution.attempt_id !== picker.dataset.currentAttempt) eligible.push(execution);
        });
        if (result.next_before !== null &&
            result.next_before !== result.items.at(-1)?.execution.attempt_id) {
          throw new Error("baseline");
        }
        const fragment = document.createDocumentFragment();
        fragment.append(option("", eligible.length ?
          "Choose an execution" : "No eligible executions in this page"));
        eligible.forEach(execution => fragment.append(option(execution.attempt_id,
          execution.status + " · " + new Date(execution.started_at).toLocaleString() +
          " · " + execution.attempt_id.slice(0,8))));
        attempts.replaceChildren(fragment);
        attempts.disabled = eligible.length === 0;
        status.textContent = eligible.length ?
          eligible.length + " eligible execution" + (eligible.length === 1 ? "" : "s") +
            " loaded. Choose one, or enter exact IDs below." :
          "No eligible executions in the latest page. Enter exact IDs below.";
      } catch {
        if (requestId === sequence) {
          resetAttempts("Saved executions unavailable");
          status.textContent =
            "Saved executions could not be loaded. Choose a run again or enter exact IDs below.";
        }
      } finally { if (requestId === sequence) options.setAttribute("aria-busy", "false"); }
    });
    attempts.addEventListener("change", () => {
      attemptId.value = attempts.value;
      status.textContent = attempts.value ?
        "Baseline selected. Compare executions to open the comparison." :
        "Choose an execution, or enter exact IDs below.";
    });
    [runId, attemptId].forEach(input => input.addEventListener("input", () => {
      ++sequence;
      runs.value = "";
      resetAttempts("Choose a run first");
      options.setAttribute("aria-busy", "false");
      status.textContent = "Using exact IDs below. Saved choices cleared.";
    }));
    runs.disabled = true;
    runs.replaceChildren(option("", "Loading saved runs…"));
    options.setAttribute("aria-busy", "true");
    status.textContent = "Loading saved runs. Exact IDs below remain available.";
    fetch("/api/v1/runs", {credentials:"same-origin", cache:"no-store"}).then(response => {
      if (!response.ok) throw new Error("baseline");
      return response.json();
    }).then(plans => {
      if (!Array.isArray(plans) || plans.length > 50) throw new Error("baseline");
      const known = new Set();
      const fragment = document.createDocumentFragment();
      fragment.append(option("", "Choose a saved run"));
      let count = 0;
      plans.forEach(plan => {
        if (!uuid(plan.run_id) || known.has(plan.run_id) ||
            !["smoke","contract","interaction","discovery"].includes(plan.suite_kind) ||
            typeof plan.inventory?.repository !== "string" ||
            plan.inventory.repository.length > 256 ||
              typeof plan.inventory.commit_sha !== "string" ||
            !/^[0-9a-f]{40}$/.test(plan.inventory.commit_sha)) throw new Error("baseline");
        known.add(plan.run_id);
        if (plan.inventory.repository === picker.dataset.repository &&
            plan.suite_kind !== "discovery") {
          fragment.append(option(plan.run_id, plan.suite_kind + " · " +
            plan.inventory.commit_sha.slice(0,8) + " · " + plan.run_id.slice(0,8)));
          count++;
        }
      });
      runs.replaceChildren(fragment);
      runs.disabled = count === 0;
      if (sequence === 0) status.textContent = count ?
        "Saved runs loaded. Choose a run, or use the exact IDs below." :
        "No eligible saved runs in the latest page. Enter exact IDs below.";
    }).catch(() => {
      runs.replaceChildren(option("", "Saved runs unavailable"));
      runs.disabled = true;
      if (sequence === 0) status.textContent =
        "Saved runs could not be loaded. Enter exact IDs below or refresh to retry.";
    }).finally(() => { if (sequence === 0) options.setAttribute("aria-busy", "false"); });
  }
});"""
)
