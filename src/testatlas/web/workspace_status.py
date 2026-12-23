"""Actionable operator observations without exposing paths or secret configuration."""

from html import escape

_MESSAGES = {
    "storage_capacity": "Evidence capacity is exhausted or over its configured limit. "
    "Review storage usage and the retention policy before another execution.",
    "cleanup_reconciliation": "Saved cleanup state needs operator reconciliation. "
    "Inspect the held attempt and original daemon; diagnostics do not release its lock.",
    "clock_uncertain": "Worker timestamps are ahead of the observing clock. "
    "Inspect clock synchronization before relying on contact status.",
    "worker_slot_reserved": "The shared worker slot is reserved. Review active work; "
    "an interrupted owner may require reconciliation before retrying.",
    "immediate_execution_unconfigured": "Immediate execution is not configured in this API. "
    "Use a configured dedicated queue worker for public credential-free runs; "
    "private or credentialed runs require an immediate execution backend.",
    "no_recent_queue_consumer": "No queue consumer has reported recently. "
    "Start or inspect the dedicated queue worker; pending requests remain saved.",
    "evidence_links_optional": "Temporary evidence sharing is optional and not configured. "
    "Owner-authenticated evidence downloads remain independent of link signing.",
}
_TITLES = {
    "attention_required": "Execution needs attention",
    "busy": "Shared execution slot is busy",
    "configuration_observed": "Execution configuration observed",
    "no_execution_route_observed": "No execution route observed",
}


def status_panel(report):
    rows = (
        (
            "Setup checks in this API",
            "Configured" if report.preflight_configured else "Not configured",
        ),
        (
            "Immediate execution",
            "Configured" if report.immediate_execution_configured else "Not configured",
        ),
        ("Recently reporting queue consumers", str(report.queue.consumers_reporting)),
        ("Shared worker slot", report.queue.worker_slot.title()),
        (
            "Evidence bytes used / limit",
            f"{report.evidence.used_bytes} / {report.evidence.limit_bytes}",
        ),
        ("Evidence bytes available", str(report.evidence.available_bytes)),
        ("Stored evidence files", str(report.evidence.artifact_count)),
        (
            "Temporary evidence links",
            "Configured" if report.evidence_links_configured else "Optional; disabled",
        ),
    )
    return (
        '<section class="panel" id="diagnostics" data-workspace-status>'
        "<h2>Workspace diagnostics</h2>"
        f"<h3>{_TITLES[report.execution_assessment]}</h3>"
        "<p>Configuration and saved observations only. Runtime readiness has not been verified; "
        "This view does not guarantee that execution can start. "
        "Actual requests recheck admission.</p>"
        "<dl>"
        + "".join(f"<dt>{escape(label)}</dt><dd>{escape(value)}</dd>" for label, value in rows)
        + "</dl>"
        "<ul>" + "".join(f"<li>{_MESSAGES[reason]}</li>" for reason in report.reasons) + "</ul>"
        '<p><a href="/api/v1/runs/workspace/status">Inspect private diagnostics JSON</a> · '
        '<a href="/dashboard/guide#workers">Worker and recovery guidance</a> · '
        '<a href="/api/v1/evidence-storage">Inspect evidence storage policy</a></p>'
        '<p class="help">No source, provider or Docker probe was performed. Observations are '
        "collected independently and can change after this page loads.</p></section>"
    )
