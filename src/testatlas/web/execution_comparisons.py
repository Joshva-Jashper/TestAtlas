"""Escaped execution history, snapshot and observed-change tables."""

import json
from html import escape
from urllib.parse import urlencode

from testatlas.web.evidence_inventory import artifact_links, evidence_inventory
from testatlas.web.execution_report import report_link
from testatlas.web.workspace import document, table_region_open

LABELS = {
    "new_failure": "New failure",
    "recovered": "Recovered",
    "still_failing": "Still failing",
    "still_passing": "Still passing",
    "inconclusive": "Inconclusive",
    "definition_changed": "Definition changed",
    "added": "Added",
    "removed": "Removed",
    "ambiguous": "Ambiguous match",
}


def history_html(plan, attempts):
    html = '<section class="panel"><h2>Execution history</h2>'
    if not attempts:
        return html + "<p>No execution attempts recorded.</p></section>"
    html += (
        "<p>Most recent 20 attempts. Open an attempt to select a baseline, "
        "including another run.</p><ol data-history-items>"
    )
    for index, attempt in enumerate(attempts):
        root = f"/dashboard/runs/{plan.run_id}/executions/{attempt.attempt_id}"
        html += (
            f'<li><a href="{root}">{attempt.attempt_id}</a> · '
            f"{attempt.events[0].occurred_at.isoformat()} · {attempt.status}"
        )
        older = next((item for item in attempts[index + 1 :] if item.status != "running"), None)
        if plan.suite_kind != "discovery" and attempt.status != "running" and older is not None:
            html += (
                f' · <a href="{root}?baseline_attempt_id={older.attempt_id}">'
                "Compare with previous execution</a>"
            )
        html += "</li>"
    html += "</ol>"
    if len(attempts) == 20:
        html += (
            f'<button class="secondary" data-history-more="{plan.run_id}" '
            f'data-before="{attempts[-1].attempt_id}">Load older executions</button>'
            '<p role="status" aria-live="polite" data-history-status></p>'
        )
    return (
        html + f'<p><a href="/api/v1/runs/{plan.run_id}/executions">'
        "Execution history API</a></p></section>"
    )


def _comparison_body(
    plan,
    attempt,
    report,
    *,
    baseline_run_id=None,
    baseline_attempt_id=None,
    comparison=None,
    current_purged=False,
    baseline_purged=False,
    links_configured=False,
):
    root = f"/dashboard/runs/{plan.run_id}/executions/{attempt.attempt_id}"
    api_root = f"/api/v1/runs/{plan.run_id}/executions/{attempt.attempt_id}"
    html = (
        "<h1>Execution snapshot and comparison</h1>"
        f'<p><a href="/dashboard/runs/{plan.run_id}">Run dashboard</a> · '
        '<a href="/dashboard/runs">All runs</a></p>'
        f'<section class="panel"><h2>{escape(plan.inventory.repository)}</h2>'
        f"<p>Run {plan.run_id} · Attempt {attempt.attempt_id}</p>"
        f"<p>Commit {attempt.commit_sha} · Status {attempt.status}. Container cleanup confirmed: "
        f"{str(attempt.cleanup_confirmed).lower()}.</p><p>{escape(report.summary)}</p>"
        f'<p><a href="{api_root}/explanation">Private JSON explanation</a></p>'
    )
    html += report_link(plan.run_id, attempt.attempt_id)
    if attempt.restricted_evidence:
        html += "<p>Credential-protected attempt: raw captures were omitted.</p>"
    html += (
        table_region_open("Selected execution results") + '<table><caption class="visually-hidden">'
        "Recorded outcomes for the selected execution</caption>"
        "<thead><tr><th>Check</th><th>Recorded outcome</th>"
        "<th>Evidence</th></tr></thead><tbody>"
    )
    for case in report.cases:
        links = artifact_links(case.artifacts, purged=current_purged)
        html += (
            f"<tr><td>{escape(case.title)}</td><td>{case.status}: "
            f"{escape(case.summary)}</td><td>{links or 'No per-test artifacts'}</td></tr>"
        )
    html += "</tbody></table></div>"
    html += evidence_inventory(attempt, configured=links_configured, purged=current_purged)
    html += "</section>"
    if plan.suite_kind == "discovery" or attempt.status == "running":
        return html + "<p>Comparisons require terminal functional test executions.</p></html>"
    html += (
        f'<section class="panel"><h2>Choose baseline</h2><form method="get" action="{root}" '
        f'data-baseline-picker data-repository="{escape(plan.inventory.repository)}" '
        f'data-current-run="{plan.run_id}" data-current-attempt="{attempt.attempt_id}">'
        '<div data-baseline-options aria-busy="false">'
        '<label>Saved baseline run<select data-baseline-run aria-label="Saved baseline run" '
        'aria-describedby="baseline-picker-help baseline-picker-status" disabled>'
        '<option value="">'
        "Choose a saved run</option></select></label>"
        "<label>Saved baseline execution<select data-baseline-attempt "
        'aria-label="Saved baseline execution" '
        'aria-describedby="baseline-picker-help baseline-picker-status" disabled><option value="">'
        "Choose a run first</option></select></label></div>"
        '<p role="status" aria-live="polite" aria-atomic="true" id="baseline-picker-status" '
        "data-baseline-status>Enter exact IDs below, or use the saved-run picker "
        "when available.</p>"
        '<p class="help" id="baseline-picker-help">Choose a saved execution above, '
        "or paste exact IDs below. "
        "The picker lists the latest 50 plans and 20 executions per selected plan.</p>"
        '<label>Baseline run ID <input name="baseline_run_id" required '
        f'minlength="36" maxlength="36" value="{baseline_run_id or plan.run_id}"></label>'
        '<label>Baseline attempt ID <input name="baseline_attempt_id" required '
        f'minlength="36" maxlength="36" value="{baseline_attempt_id or ""}"></label>'
        '<button type="submit">Compare executions</button></form>'
        "<p>Only unchanged definitions with passed/failed outcomes are compared directly. "
        "Changed or missing checks are not inferred regressions.</p></section>"
    )
    if comparison is None:
        return html + "</html>"
    baseline = comparison.baseline
    if not baseline.cleanup_confirmed or not comparison.current.cleanup_confirmed:
        html += (
            '<p role="alert">At least one execution needs worker cleanup reconciliation. '
            "Comparison describes recorded checks only.</p>"
        )
    html += (
        '<section class="panel"><h2>Observed changes</h2>'
        f'<p>Baseline: <a href="/dashboard/runs/{baseline.run_id}/executions/'
        f'{baseline.attempt_id}">{baseline.attempt_id}</a>'
        f" · Commit {baseline.commit_sha} · {baseline.status}.</p>"
    )
    if baseline_purged:
        html += (
            '<p role="status">Baseline evidence files expired under retention. '
            "Recorded outcomes and comparison counts are unchanged.</p>"
        )
    html += (
        f"<p>Same commit: {comparison.same_commit}. "
        f"Declared setup changed: {comparison.setup_changed}. "
        f"Credential profile changed: {comparison.credential_profile_changed}.</p>"
    )
    html += "<ul>" + "".join(f"<li>{escape(note)}</li>" for note in comparison.notes) + "</ul>"
    html += (
        "<p>"
        + " · ".join(f"{label}: {comparison.counts[key]}" for key, label in LABELS.items())
        + "</p>"
    )
    html += (
        table_region_open("Observed execution changes") + '<table><caption class="visually-hidden">'
        "Observed changes against the selected baseline</caption>"
        "<thead><tr><th>Change</th><th>Baseline</th><th>Current</th>"
        "<th>Duration difference</th></tr></thead><tbody>"
    )

    def side(items, *, purged):
        if not items:
            return "Not selected"
        values = []
        for item in items:
            status = item.outcome.status if item.outcome else "No recorded outcome"
            value = f"<p>{escape(item.title)} — {status}</p>"
            value += artifact_links(item.artifacts, purged=purged)
            value += (
                "<details><summary>Saved check definition</summary><pre>"
                f"{escape(json.dumps(item.definition, indent=2))}</pre>"
                f"<p>SHA-256: {item.definition_digest}</p></details>"
            )
            values.append(value)
        return "".join(values)

    for case in comparison.cases:
        delta = (
            f"{case.duration_change_ms:+d} ms"
            if case.duration_change_ms is not None
            else "Not compared"
        )
        html += (
            f"<tr><td>{LABELS[case.change]}<br>{case.kind.upper()} {escape(case.path)}</td>"
            f"<td>{side(case.baseline, purged=baseline_purged)}</td>"
            f"<td>{side(case.current, purged=current_purged)}</td><td>{delta}</td></tr>"
        )
    query = urlencode(
        {"baseline_run_id": baseline.run_id, "baseline_attempt_id": baseline.attempt_id}
    )
    html += (
        f'</tbody></table></div><p><a href="{api_root}/comparison?{escape(query, quote=True)}">'
        "Private JSON comparison</a></p></section></html>"
    )
    return html


def comparison_document(plan, attempt, report, **kwargs):
    body = _comparison_body(plan, attempt, report, **kwargs).removesuffix("</html>")
    return document(
        "Execution snapshot",
        body,
    )
