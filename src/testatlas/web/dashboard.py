from __future__ import annotations

from collections.abc import Sequence
from html import escape
from typing import Protocol

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from testatlas.domain.dashboard import ModuleTestSummary, TestStatus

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
_CSS = """
:root {
  color-scheme: light;
  font-family: Inter, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont,
    "Segoe UI", sans-serif;
  color: #20212a;
  background: #f7f8fb;
  font-synthesis: none;
  text-rendering: optimizeLegibility;
  --indigo: #4f46e5;
  --muted: #626779;
  --line: #dfe2eb;
}
* { box-sizing: border-box; }
body { margin: 0; min-width: 320px; }
main {
  max-width: 1440px;
  margin: 0 auto;
  padding: clamp(1.25rem, 4vw, 3.5rem);
}
.eyebrow {
  color: var(--indigo);
  font-size: .75rem;
  font-weight: 750;
  letter-spacing: .12em;
  text-transform: uppercase;
}
h1 {
  margin: .45rem 0 .4rem;
  font-size: clamp(1.8rem, 4vw, 2.6rem);
  letter-spacing: -.04em;
}
.lede, .definition, .muted { color: var(--muted); }
.lede { max-width: 60rem; line-height: 1.6; }
.panel {
  margin-top: 2rem;
  padding: clamp(1rem, 2vw, 1.5rem);
  background: #fff;
  border: 1px solid var(--line);
  border-radius: 14px;
  box-shadow: 0 8px 30px rgb(32 33 42 / 4%);
}
.panel-heading {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 1rem;
  flex-wrap: wrap;
}
.panel-heading h2 { margin: 0; font-size: 1.2rem; }
.panel-heading p { margin: 0; color: var(--muted); font-size: .9rem; }
.legend {
  display: flex;
  flex-wrap: wrap;
  gap: .65rem 1rem;
  list-style: none;
  margin: 1.1rem 0;
  padding: 0;
  color: #454958;
  font-size: .78rem;
}
.legend li { display: inline-flex; align-items: center; gap: .38rem; }
.legend-swatch { width: .7rem; height: .7rem; border-radius: 2px; }
.table-scroll { overflow-x: auto; }
.module-table {
  width: 100%;
  min-width: 1040px;
  border-collapse: collapse;
  font-size: .875rem;
}
.module-table th, .module-table td {
  border-top: 1px solid var(--line);
  padding: .85rem .55rem;
  text-align: left;
  vertical-align: middle;
}
.module-table thead th {
  color: var(--muted);
  font-size: .72rem;
  font-weight: 700;
  letter-spacing: .04em;
}
.module-table tbody th { min-width: 185px; font-weight: 650; }
.numeric { text-align: right !important; font-variant-numeric: tabular-nums; }
.module-name, .module-state { display: block; }
.module-state {
  margin-top: .2rem;
  color: var(--muted);
  font-size: .75rem;
  font-weight: 450;
}
.chart-cell { min-width: 205px; }
.bar-track {
  height: 16px;
  width: 100%;
  overflow: hidden;
  background: #f1f2f6;
  border-radius: 999px;
}
.bar-fill { display: flex; width: 100%; height: 100%; }
.bar-segment { display: block; height: 100%; }
.bar-empty {
  display: flex;
  align-items: center;
  padding-left: .5rem;
  color: var(--muted);
  font-size: .68rem;
}
.status-passed { background: #198754; }
.status-failed { background: #c93542; }
.status-skipped { background: #8790a3; }
.status-inconclusive { background: #a56a00; }
.status-blocked { background: #7254a8; }
.status-not_run { background: #cbd0dc; }
.definition { margin: 1rem 0 0; font-size: .8rem; line-height: 1.5; }
.test-details { margin-top: .4rem; font-size: .76rem; font-weight: 450; }
.test-details summary { width: fit-content; color: var(--indigo); cursor: pointer; }
.test-list { margin: .5rem 0 0; padding-left: 1.1rem; font-weight: 450; }
.test-list li {
  display: flex;
  justify-content: space-between;
  gap: .8rem;
  padding: .3rem 0;
}
.test-title { overflow-wrap: anywhere; }
.test-status { flex: 0 0 auto; color: var(--muted); }
.empty-state {
  margin: 1rem 0 0;
  padding: 1.5rem;
  border: 1px dashed var(--line);
  border-radius: 10px;
}
.empty-state h2 { margin: 0 0 .4rem; font-size: 1.05rem; }
.empty-state p {
  margin: 0;
  max-width: 46rem;
  color: var(--muted);
  line-height: 1.6;
}
.visually-hidden {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}
:focus-visible { outline: 3px solid var(--indigo); outline-offset: 3px; }
@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after {
    scroll-behavior: auto !important;
    animation-duration: .01ms !important;
    animation-iteration-count: 1 !important;
    transition-duration: .01ms !important;
  }
}
"""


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


def render_dashboard(modules: Sequence[ModuleTestSummary]) -> str:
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
            '<div class="table-scroll"><table class="module-table">'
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
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light">
  <title>TestAtlas · Module test counts</title>
  <style>
{_CSS}
  </style>
</head>
<body>
  <main>
    <header>
      <div class="eyebrow">TestAtlas · Results</div>
      <h1>Module test counts</h1>
      <p class="lede">See generated tests and their latest outcomes by module. Each bar is paired
      with exact counts and an expandable test list.</p>
    </header>
    <section class="panel" aria-labelledby="graph-title">
      <div class="panel-heading">
        <h2 id="graph-title">Tests by module</h2>
        <p>Counts reflect the latest available results.</p>
      </div>
      <ul class="legend" aria-label="Test status legend">{legend}</ul>
      {content}
    </section>
  </main>
</body>
</html>"""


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
