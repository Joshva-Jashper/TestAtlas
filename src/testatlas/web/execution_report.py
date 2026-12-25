"""Standalone escaped HTML; no runtime assets, scripts, captures or download grants."""

from html import escape

REPORT_CSP = "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"


def report_link(run_id, attempt_id):
    return (
        f'<p><a data-execution-report href="/api/v1/runs/{run_id}/executions/{attempt_id}/report" '
        f'download="testatlas-{run_id}-{attempt_id}.html">'
        'Download execution report</a> <span data-report-status role="status" aria-live="polite">'
        "</span></p><p>Metadata only. Review private names, titles and "
        "paths before sharing; raw captures, test input values and temporary links are omitted.</p>"
    )


def value(item):
    if item is None:
        return "not recorded"
    return escape(str(item).lower() if isinstance(item, bool) else str(item))


def table(caption, rows):
    if not rows:
        return "<p>No records.</p>"
    headers = tuple(rows[0])
    return (
        '<div class="scroll"><table><caption>'
        + escape(caption)
        + "</caption><thead><tr>"
        + "".join('<th scope="col">' + escape(key) + "</th>" for key in headers)
        + "</tr></thead><tbody>"
        + "".join(
            "<tr>" + "".join("<td>" + value(row[key]) + "</td>" for key in headers) + "</tr>"
            for row in rows
        )
        + "</tbody></table></div>"
    )


def report_document(report):
    identity = "".join(
        "<dt>" + escape(key) + "</dt><dd>" + value(item) + "</dd>"
        for key, item in report["identity"].items()
    )
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta http-equiv="Content-Security-Policy" content="'
        + escape(REPORT_CSP, quote=True)
        + '"><meta name="referrer" content="no-referrer"><title>TestAtlas execution report</title>'
        "<style>body{font:16px/1.5 system-ui,sans-serif;color:#172033;background:white;"
        "margin:2rem}h1,h2{line-height:1.2}dt{font-weight:bold}dd{margin:0 0 .6rem;"
        "overflow-wrap:anywhere}.scroll{overflow:auto}table{border-collapse:collapse;width:100%;"
        "font-size:.875rem}caption{text-align:left;font-weight:bold}th,td{border:1px solid #aab;"
        "padding:.5rem;text-align:left;vertical-align:top;overflow-wrap:anywhere}"
        "@media print{body{margin:0;max-width:none}.scroll{overflow:visible}table{font-size:8pt}"
        "thead{display:table-header-group}tr{break-inside:avoid}}</style></head><body><main>"
        "<h1>TestAtlas execution report</h1><p>Saved execution metadata for offline review. "
        "Review private repository names, titles and paths before sharing. Raw captures, full "
        "test definitions, input values, credential fields and temporary links are omitted. "
        "This is not an automatically redacted public report.</p><h2>Selected execution</h2><dl>"
        + identity
        + "</dl><p>"
        + escape(report["summary"])
        + "</p>"
        "<p>Failures describe observations; underlying causes remain unconfirmed. Assumption-based "
        "expectations need review before reporting a defect. Missing outcomes are not passes. "
        "Running executions are changing snapshots; a cleanup safety hold still requires "
        "operator review.</p><h2>Outcome counts</h2>"
        + table("Recorded checks", [report["counts"]])
        + "<h2>Checks</h2>"
        + table("Selected test outcomes", report["cases"])
        + "<h2>Evidence inventory</h2><p>Metadata and original hashes only. File bytes were not "
        "loaded or verified for this export. No purge recorded does not guarantee availability "
        "or integrity. Availability may change after export. Purged or restricted captures "
        "are not reconstructed.</p>"
        + table("Recorded evidence metadata", report["artifacts"])
        + "</main></body></html>"
    )
