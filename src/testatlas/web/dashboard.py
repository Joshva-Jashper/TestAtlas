from __future__ import annotations

from collections.abc import Sequence
from html import escape
from typing import Protocol

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from testatlas.domain.dashboard import ModuleTestSummary, TestStatus
from testatlas.web.workspace import document, table_region_open

router = APIRouter(tags=["dashboard"])

_STATUS_ORDER = (
    TestStatus.PASSED,
    TestStatus.FAILED,
    TestStatus.SKIPPED,
    TestStatus.INCONCLUSIVE,
    TestStatus.BLOCKED,
    TestStatus.NOT_RUN,
)
_STATUS_LABELS = {
    TestStatus.PASSED: "Passed",
    TestStatus.FAILED: "Failed",
    TestStatus.SKIPPED: "Skipped",
    TestStatus.INCONCLUSIVE: "Inconclusive",
    TestStatus.BLOCKED: "Blocked",
    TestStatus.NOT_RUN: "Not run",
}
_EXECUTED_DEFINITION = "Executed counts include passed, failed, skipped, and inconclusive tests."


class DashboardModuleSource(Protocol):
    """Provide visible run data only after authentication and tenant checks are added."""

    async def get_module_summaries(self) -> Sequence[ModuleTestSummary]: ...


class EmptyDashboardModuleSource:
    """Safe default until persisted run results are connected to the dashboard."""

    async def get_module_summaries(self) -> Sequence[ModuleTestSummary]:
        return ()


def _render_test_list(module: ModuleTestSummary) -> str:
    if not module.tests:
        return '<p class="muted">No tests have been generated for this module.</p>'

    test_items = "".join(
        '<li><span class="test-title">'
        f"{escape(test.title)}"
        '</span><span class="test-status">'
        f"{escape(_STATUS_LABELS[test.status])}"
        "</span></li>"
        for test in module.tests
    )
    return f'<ul class="test-list">{test_items}</ul>'


def _render_module_row(module: ModuleTestSummary) -> str:
    module_name = escape(module.module_name)
    counts = module.status_counts
    generated = module.generated_count
    executed = module.executed_count
    if generated == 0:
        state = "No tests generated"
    elif executed == 0 and counts[TestStatus.NOT_RUN] > 0:
        state = "Not yet run"
    else:
        state = f"{executed} executed"

    accessible_parts = [f"{_STATUS_LABELS[status]}: {counts[status]}" for status in _STATUS_ORDER]
    chart_description = escape(
        f"{module.module_name}: {generated} generated; {executed} executed; "
        + "; ".join(accessible_parts)
    )

    if generated:
        segments = "".join(
            '<span class="bar-segment status-'
            f"{status.value}"
            '" style="width:'
            f"{counts[status] / generated * 100:.4f}%"
            '" title="'
            f"{escape(_STATUS_LABELS[status])}: {counts[status]}"
            '"></span>'
            for status in _STATUS_ORDER
            if counts[status] > 0
        )
        bar = (
            '<div class="bar-track" role="img" aria-label="'
            f'{chart_description}"><div class="bar-fill">{segments}</div></div>'
        )
    else:
        bar = (
            '<div class="bar-track bar-empty" role="img" aria-label="'
            f'{chart_description}"><span>No tests</span></div>'
        )

    count_cells = "".join(f'<td class="numeric">{counts[status]}</td>' for status in _STATUS_ORDER)
    test_list = _render_test_list(module)
    if module.tests:
        details = (
            '<details class="test-details"><summary>View tests '
            f"({generated})</summary>{test_list}</details>"
        )
    else:
        details = '<span class="muted">No test cases</span>'

    return (
        "<tr>"
        '<th scope="row"><span class="module-name">'
        f'{module_name}</span><span class="module-state">{escape(state)}</span>'
        f"{details}</th>"
        f'<td class="chart-cell">{bar}</td>'
        f'<td class="numeric">{generated}</td>'
        f'<td class="numeric">{executed}</td>'
        f"{count_cells}"
        "</tr>"
    )


def render_dashboard(modules: Sequence[ModuleTestSummary], *, fragment=False) -> str:
    sorted_modules = sorted(
        modules, key=lambda module: (module.module_name.casefold(), module.module_id)
    )
    if sorted_modules:
        rows = "".join(_render_module_row(module) for module in sorted_modules)
        status_headers = "".join(
            f'<th scope="col" class="numeric">{_STATUS_LABELS[status]}</th>'
            for status in _STATUS_ORDER
        )
        content = (
            table_region_open("UI and API module results") + '<table class="module-table">'
            '<caption class="visually-hidden">'
            "Test counts and outcomes by module"
            "</caption><thead><tr>"
            '<th scope="col">Module</th><th scope="col">Test status graph</th>'
            '<th scope="col" class="numeric">Generated</th>'
            '<th scope="col" class="numeric">Executed</th>'
            f"{status_headers}</tr></thead><tbody>{rows}</tbody></table></div>"
            f'<p class="definition">{_EXECUTED_DEFINITION} '
            "Blocked and not-run tests are shown separately and are not included "
            "in the executed total.</p>"
        )
    else:
        content = (
            '<section class="empty-state" aria-labelledby="empty-title">'
            '<h2 id="empty-title">No module results yet</h2>'
            "<p>Module test counts will appear here when a run produces test results. "
            "No example or estimated counts are shown.</p>"
            "</section>"
        )

    legend = "".join(
        '<li><span class="legend-swatch status-'
        f"{status.value}"
        '" aria-hidden="true"></span>'
        f"{_STATUS_LABELS[status]}"
        "</li>"
        for status in _STATUS_ORDER
    )
    if fragment:
        return (
            '<section class="panel" aria-labelledby="graph-title"><div class="panel-heading">'
            '<h2 id="graph-title">Tests by module</h2><p>Latest recorded outcomes</p></div>'
            f'<ul class="legend" aria-label="Test status legend">{legend}</ul>{content}</section>'
        )
    return document(
        "Module test counts",
        '<header><div class="eyebrow">TestAtlas · Results</div><h1>Module test counts</h1>'
        '<p class="lede">See generated tests and their latest outcomes by module. Each bar is '
        "paired with exact counts and an expandable test list.</p>"
        '<a class="button" href="/dashboard/runs">Open saved run workspace</a></header>'
        '<section class="panel" aria-labelledby="graph-title"><div class="panel-heading">'
        '<h2 id="graph-title">Tests by module</h2>'
        "<p>Counts reflect the latest available results.</p>"
        f'</div><ul class="legend" aria-label="Test status legend">{legend}</ul>'
        f"{content}</section>",
        script=False,
    )


@router.get("/dashboard", response_class=HTMLResponse, include_in_schema=False)
async def dashboard_page(request: Request) -> HTMLResponse:
    source: DashboardModuleSource = request.app.state.dashboard_module_source
    modules = await source.get_module_summaries()
    return HTMLResponse(
        content=render_dashboard(modules),
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": (
                "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"
            ),
        },
    )
