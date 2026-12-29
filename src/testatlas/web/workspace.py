"""Shared, server-rendered workspace; data and credentials stay on existing API paths."""

from html import escape

from testatlas.web.private_access import access_fields
from testatlas.web.workspace_status import status_panel

CSS = r"""
.storage-presets{display:flex;flex-wrap:wrap;gap:8px}
.artifact-list{padding-left:1.25rem;overflow-wrap:anywhere}
[data-link-history]{overflow-wrap:anywhere}
.evidence-image{max-width:100%;max-height:520px;object-fit:contain;border:1px solid #dde2e8;
border-radius:8px}figure{margin:16px 0}figcaption{font-size:.875rem;margin-top:8px}
.outcome-observations{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));
gap:8px;list-style:none;padding:0}.outcome-observations li{background:#f6f7fb;padding:10px;
border-radius:6px;font-size:.875rem}

[data-model-form],[data-failure-ai]{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));
gap:0 18px}
[data-model-form]>p,[data-failure-ai]>p{grid-column:1/-1}
[data-model-form]>button,[data-failure-ai]>button{grid-column:1/-1;justify-self:start}
@media(max-width:760px){[data-model-form],[data-failure-ai]{grid-template-columns:1fr}}

h1,h2,h3,.topbar span,.metric strong{overflow-wrap:anywhere}

:root{color-scheme:light;
--ink:#202733;
--muted:#526072;
--line:#dde2e8;
--accent:#1d4ed8;

--soft:#eef2f6;
--nav:#f1f3f6;
--good:#147a55;
--bad:#b72d46;
font-family:ui-sans-serif,
system-ui,-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;
color:var(--ink);
background:#f7f8fa;

font-synthesis:none;
text-rendering:optimizeLegibility;
font-size:16px}
*{box-sizing:border-box}body{margin:0;
min-width:320px}a{color:#1d4ed8;
text-underline-offset:3px}
a:hover{color:#173da6}button,input,select,textarea{font:inherit}button,.button{display:inline-flex;

align-items:center;
justify-content:center;
gap:.5rem;
min-height:44px;
border:1px solid transparent;

border-radius:9px;
padding:.65rem 1rem;
background:var(--accent);
color:white;
font-weight:500;

cursor:pointer;
text-decoration:none;
line-height:1.3}button:hover,.button:hover{background:#173da6;
color:white}
button:disabled{opacity:.6;
cursor:wait}.secondary{background:white;
color:var(--ink);
border-color:var(--line)}
.secondary:hover{background:var(--soft);
color:var(--ink)}input:not([type=checkbox]),select,textarea{
width:100%;
min-height:44px;
padding:.7rem .85rem;
border:1px solid #bfc7d7;
border-radius:8px;

background:white;
color:var(--ink);
margin:.4rem 0 .8rem}input[type=checkbox]{accent-color:var(--accent);

width:18px;
height:18px;
vertical-align:middle;
margin-right:.45rem}select{appearance:none;
padding-right:2rem;

background-image:linear-gradient(45deg,transparent 50%,#526072 50%),
linear-gradient(135deg,#526072 50%,transparent 50%);

background-position:calc(100% - 18px) 50%,calc(100% - 13px) 50%;
background-size:5px 5px;
background-repeat:no-repeat}
label{display:block;
font-size:.9375rem;
font-weight:550;
margin-top:.6rem}label:has(input[type=checkbox]){
font-weight:450;
line-height:1.65}form{max-width:950px}form p{margin:.6rem 0}.sidebar{position:fixed;

inset:0 auto 0 0;
width:236px;
background:var(--nav);
color:#b9c2dc;
padding:30px 20px;
display:flex;

flex-direction:column;
z-index:5}.brand{display:flex;
align-items:center;
gap:11px;
color:white;
text-decoration:none;

font-size:1.35rem;
font-weight:600;
letter-spacing:-.04em}.brand-mark{display:grid;
place-items:center;

width:37px;
height:37px;
border-radius:11px;
background:#1d4ed8;
font-size:1rem;
letter-spacing:-.07em}
.workspace-label{font-size:.875rem;
margin:12px 0 32px 48px;
color:#a4aecb}.sidebar nav a{display:flex;

align-items:center;
gap:13px;
padding:12px 14px;
border-radius:8px;
color:#bec8e1;
text-decoration:none;

font-weight:550;
margin:5px 0}.sidebar nav a:hover,.sidebar nav a[aria-current=page]{color:white;
background:#303750}
.nav-icon{font-size:1rem;
width:19px;
text-align:center;
color:#526072}.sidebar-foot{margin-top:auto;

padding:22px 12px 0;
border-top:1px solid #363d56;
font-size:.875rem;
line-height:1.65}.sidebar-foot strong{
color:#e1e6f3;
display:block}.workspace{margin-left:236px}.topbar{height:77px;
padding:0 36px;
border-bottom:
1px solid var(--line);
background:white;
display:flex;
align-items:center;
justify-content:space-between;
gap:1rem}
.topbar span{color:var(--muted);
font-size:.875rem}.owner{display:flex;
align-items:center;
gap:10px}
.owner-badge{background:var(--soft);
color:#1d4ed8;
border-radius:50%;
width:32px;
height:32px;
display:grid;

place-items:center;
font-weight:500}.content{max-width:1480px;
padding:32px 36px 70px;
margin:auto;
min-width:0}
h1{font-size:clamp(1.8rem,3vw,2.4rem);
line-height:1.2;
letter-spacing:-.045em;
margin:.4rem 0 .7rem}
h2{font-size:1.2rem;
letter-spacing:-.025em;
margin:0 0 .6rem}h3{font-size:1.05rem;
margin:1.3rem 0 .6rem}
p{line-height:1.65;
overflow-wrap:anywhere}.muted,.lede,.definition{color:var(--muted)}.lede{margin-top:0;

max-width:760px}.eyebrow{text-transform:uppercase;
letter-spacing:.11em;
font-size:.8125rem;
font-weight:500;

color:var(--accent)}.page-heading{display:flex;
justify-content:space-between;
align-items:center;
gap:1rem;

margin-bottom:25px}.page-heading p{margin-bottom:0}.panel{background:white;
border:1px solid var(--line);

border-radius:14px;
padding:24px;
margin:22px 0;
box-shadow:0 3px 7px #20273303;
scroll-margin-top:20px}
.panel .panel{box-shadow:none;
margin:18px 0}.panel-heading{display:flex;
justify-content:space-between;

align-items:center;
gap:1rem;
flex-wrap:wrap}.panel-heading p{margin:0;
color:var(--muted);
font-size:.875rem}
.metrics{display:grid;
grid-template-columns:repeat(4,minmax(0,1fr));
gap:16px;
margin:26px 0}
.metric{background:white;
border:1px solid var(--line);
border-radius:12px;
padding:20px;
min-width:0}
.metric span{color:var(--muted);
font-size:.875rem;
display:block}.metric strong{display:block;
font-size:2rem;

letter-spacing:-.06em;
font-weight:500;
margin:9px 0}.metric small{color:var(--muted);
font-size:.8125rem}
.intake{border:1px solid #dde2e8;
background:#fff}.intake-grid{
display:grid;
grid-template-columns:1fr 1.25fr;
gap:40px;
align-items:center}.intake h2{font-size:1.6rem;

line-height:1.25;
letter-spacing:-.04em}.input-action{display:flex;
align-items:start;
gap:10px}
.input-action input{margin:0}.input-action button{white-space:nowrap}.help{font-size:.875rem;

color:var(--muted);
margin-bottom:0}.chip{display:inline-block;
padding:4px 10px;
border-radius:6px;

background:#edf0f6;
color:#4f5970;
font-size:.8125rem;
font-weight:500;
white-space:nowrap}.chip.good{
background:#e1f4eb;
color:#146845}.chip.bad{background:#fbe7ec;
color:#a5233c}.chip.warn{background:#fff1d8;

color:#865a0b}.chip.accent{background:var(--soft);
color:#5945c0}.toolbar{display:flex;
gap:14px;

align-items:end;
flex-wrap:wrap;
margin:18px 0}.toolbar label{min-width:170px;
flex:1;
max-width:420px}
.toolbar input,.toolbar select{margin-bottom:0}.table-scroll{overflow-x:auto;
max-width:100%}.table-scroll:focus-visible{outline-offset:-3px}table{
width:100%;
border-collapse:collapse;
font-size:.9375rem}th{text-align:left;
color:var(--muted);

font-size:.8125rem;
font-weight:500;
background:#fafbfe}td,th{padding:15px 14px;
border-bottom:1px solid
var(--line);
vertical-align:middle}td:first-child,th:first-child{padding-left:0}td:last-child,
th:last-child{padding-right:0}td a{font-weight:600}td small{display:block;
font-size:.8125rem;

color:var(--muted);
margin-top:5px}.repo-name{font-weight:500}.mono,code{font-family:ui-monospace,
SFMono-Regular,Consolas,monospace;
font-size:.875em;
overflow-wrap:anywhere}code{background:#eef0f7;

padding:3px 6px;
border-radius:5px}pre{background:#f6f7fb;
border:1px solid var(--line);
border-radius:9px;

padding:16px;
white-space:pre-wrap;
overflow-wrap:anywhere;
font-size:.875rem;
line-height:1.6;
max-width:100%;

overflow:auto}.empty-state{text-align:center;
border:1px dashed #cbd2e2;
border-radius:12px;
padding:40px 20px;

margin:18px 0}.empty-state p{max-width:600px;
margin:.6rem auto;
color:var(--muted)}.empty-icon{
width:48px;
height:48px;
display:grid;
place-items:center;
margin:0 auto 16px;
border-radius:12px;

background:var(--soft);
color:var(--accent);
font-size:1.5rem}.run-nav{display:flex;
flex-wrap:wrap;
gap:6px;

margin:25px 0;
border-bottom:1px solid var(--line);
padding-bottom:10px}.run-nav a{padding:8px 12px;

font-weight:600;
font-size:.875rem;
text-decoration:none;
border-radius:7px;
color:#596279}
.run-nav a:hover{background:var(--soft);
color:#1d4ed8}.actions{display:flex;
gap:10px;
flex-wrap:wrap;

margin:16px 0}.callout{border-left:3px solid #1d4ed8;
background:#f1f3f6;
padding:12px 16px;
border-radius:5px;

line-height:1.65}.callout.warning{border-color:#b78527;
background:#fff8e9}.split{display:grid;

grid-template-columns:minmax(0,1.5fr) minmax(0,1fr);
gap:22px}.split .panel{margin-top:0}
summary{cursor:pointer;
font-weight:600;
line-height:1.6;
overflow-wrap:anywhere}details{padding:14px;

border:1px solid var(--line);
border-radius:9px;
margin:12px 0;
background:#fff}details[open]>summary{
margin-bottom:10px}details p,details li{font-size:.9375rem}ul,ol{padding-left:1.4rem;
line-height:1.75}
[role=status]:not(:empty){background:#eef2f6;
padding:11px 14px;
border-radius:7px;
font-size:.9375rem}
[role=alert]{background:#fff0f2;
padding:14px;
border-radius:8px;
color:#8f1b33}.section-title{display:flex;

align-items:center;
gap:10px}.step-list{list-style:none;
padding:0;
display:flex;
gap:7px;
flex-wrap:wrap}
.step-list li{padding:7px 11px;
background:#eef2f6;
border-radius:6px;
color:#1d4ed8;
font-size:.875rem}
.flow-grid{display:grid;
grid-template-columns:repeat(3,1fr);
gap:18px}.flow-card{border:1px solid var(--line);

border-radius:12px;
padding:20px}.flow-card span{color:var(--accent);
font-size:.875rem;
font-weight:500}
.flow-card h3{margin-top:10px}.flow-card p{color:var(--muted);
font-size:.9375rem}.visually-hidden{
position:absolute;
width:1px;
height:1px;
padding:0;
margin:-1px;
overflow:hidden;
clip:rect(0,0,0,0);

white-space:nowrap;
border:0}[hidden]{display:none!important}:focus-visible{outline:3px solid #1d4ed8;

outline-offset:3px}.skip-link{position:fixed;
left:12px;
max-width:calc(100vw - 24px);
overflow-wrap:anywhere;
top:-60px;
background:#fff;
padding:14px;
z-index:20}
.skip-link:focus{top:10px}.legend{display:flex;
flex-wrap:wrap;
gap:10px 18px;
list-style:none;
padding:0;

font-size:.875rem;
color:var(--muted)}.legend li{display:inline-flex;
align-items:center;
gap:7px}
.legend-swatch{width:10px;
height:10px;
border-radius:3px}.module-table{min-width:960px;
font-size:.875rem}
.numeric{text-align:right}.module-name,.module-state{display:block}.module-state{font-weight:450;

font-size:.8125rem;
color:var(--muted);
margin-top:4px}.chart-cell{min-width:180px}.bar-track{height:14px;

width:100%;
overflow:hidden;
background:#edf0f6;
border-radius:20px}.bar-fill{display:flex;
width:100%;
height:100%}
.bar-segment{display:block;
height:100%}.bar-empty{font-size:.75rem;
color:var(--muted)}.status-passed{
background:#198754}
.status-failed{background:#c93542}
.status-skipped{background:#8790a3}
.status-inconclusive{
background:#a56a00}.status-blocked{background:#8b651c}.status-not_run{background:#cbd0dc}
.test-details{padding:10px 0;
border:0;
font-size:.875rem}.test-list li{display:flex;
gap:16px;

justify-content:space-between}.test-title{overflow-wrap:anywhere}.test-status{color:var(--muted)}
.definition{font-size:.875rem}.footer-note{color:var(--muted);
font-size:.875rem;
margin-top:28px}
@media(max-width:1100px){.sidebar{width:205px;
padding:25px 14px}.workspace{margin-left:205px}
.content{padding:26px 22px}.topbar{padding:0 22px}.intake-grid{grid-template-columns:1fr;
gap:10px}
.metrics{gap:10px}.metric{padding:15px}.split{grid-template-columns:1fr}}
@media(max-width:760px){.sidebar{position:static;
width:100%;
padding:16px 18px}.brand{font-size:1.15rem}
.workspace-label,.sidebar-foot{display:none}.sidebar nav{display:flex;
gap:7px;
overflow-x:auto;
margin-top:12px}
.sidebar nav a{white-space:nowrap;
padding:9px 11px;
font-size:.875rem}.nav-icon{display:none}
.workspace{margin-left:0}.topbar{height:58px;
padding:0 18px}.owner span{display:none}.content{padding:24px 16px}
.page-heading{align-items:start;
flex-direction:column}.metrics{grid-template-columns:repeat(2,minmax(0,1fr))}
.panel{padding:18px;
margin:18px 0}.input-action{flex-direction:column}.input-action button{width:100%}
.flow-grid{grid-template-columns:1fr}.skip-link{left:10px}.toolbar label{max-width:none}
.module-table{min-width:900px}
td,th{padding:12px 10px}.run-nav a{padding:8px}
.intake h2{font-size:1.45rem}}
@media(prefers-reduced-motion:reduce){*{scroll-behavior:auto!important;
animation:none!important}}
/* QA workbench: quiet controls; source and execution data carry the emphasis. */
:root{--surface:#fff;--raised:#eef2f6;--text-secondary:#526072;--mono:ui-monospace,
'SFMono-Regular',Consolas,'Liberation Mono',monospace}
body{font-size:15px}h1,h2,h3,h4,h5{font-weight:500;letter-spacing:0;line-height:1.25}
h1{font-size:32px;margin:8px 0 16px}h2{font-size:22px}h3{font-size:18px}
button,.button{font-weight:500;border-radius:8px;padding:8px 16px;
transition:background-color 140ms ease-out,border-color 140ms ease-out,color 140ms ease-out}
button:disabled{cursor:not-allowed;opacity:.55}
button:focus-visible,a:focus-visible,input:focus-visible,select:focus-visible,
textarea:focus-visible,summary:focus-visible,[tabindex]:focus-visible{
outline:2px solid #1d4ed8;outline-offset:3px}
input:not([type=checkbox]),select,textarea{border-color:#b7c0cc;padding:8px 12px;
margin:8px 0 16px;border-radius:8px}
label{font-weight:500;margin-top:8px}code,pre,time{font-family:var(--mono)}
.sidebar{width:248px;padding:32px 16px;background:#f1f3f6;color:#526072;
border-right:1px solid var(--line)}
.brand{color:var(--ink);font-size:20px;font-weight:600;gap:12px;letter-spacing:0}
.brand-mark{width:32px;height:32px;border-radius:4px;background:var(--ink);
color:#fff;letter-spacing:0;font-size:12px;font-family:var(--mono)}
.workspace-label{margin:12px 0 32px 44px;color:#526072;font-size:13px}
.sidebar nav a{gap:12px;padding:8px 12px;margin:4px 0;min-height:36px;color:#526072}
.sidebar nav a:hover,.sidebar nav a[aria-current=page]{background:#e5eaf1;color:#202733}
.sidebar nav a[aria-current=page]{box-shadow:inset 3px 0 #1d4ed8}
.nav-icon,.empty-icon{display:none}.sidebar-foot{border-color:#dde2e8;
padding:24px 12px 0;font-size:13px}.sidebar-foot strong{color:#202733;font-weight:500}
.workspace{margin-left:248px}.topbar{height:64px;padding:0 32px}
.owner-badge{background:#eef2f6;color:#526072;font-weight:500}
.content{padding:32px 32px 64px;max-width:1520px}.page-heading{margin-bottom:24px}
.eyebrow{text-transform:none;letter-spacing:0;font-weight:500;font-size:13px;color:#526072}
.panel{border-radius:12px;padding:24px;margin:24px 0;box-shadow:none}
.panel .panel{margin:16px 0}.metrics{margin:24px 0;gap:16px}
.metric strong{letter-spacing:0;font-weight:500;font-variant-numeric:tabular-nums;margin:8px 0}
.intake{background:#fff;border-color:var(--line)}.intake-grid{gap:32px}
.intake h2{letter-spacing:0}.owner,.chip,.test-status,.bar-empty{font-variant-numeric:tabular-nums}
@media(max-width:1100px){.sidebar{width:224px;padding:24px 16px}
.workspace{margin-left:224px}.content{padding:24px}.topbar{padding:0 24px}}
@media(max-width:760px){.sidebar{width:100%;padding:16px;border-right:0;
border-bottom:1px solid var(--line)}.workspace{margin-left:0}.content{padding:24px 16px}
.topbar{padding:0 16px}.panel{padding:16px;margin:16px 0}.page-heading{gap:16px}}

"""


def document(title, body, *, active="runs", script=True):
    nav = "".join(
        f'<a href="{url}"'
        + (' aria-current="page"' if key == active else "")
        + f'><span class="nav-icon" aria-hidden="true">{icon}</span>{label}</a>'
        for key, url, icon, label in (
            ("runs", "/dashboard/runs", "▦", "Runs & repositories"),
            ("workers", "/dashboard/workers", "◉", "Queue & workers"),
            ("storage", "/dashboard/storage", "▣", "Evidence storage"),
            ("guide", "/dashboard/guide", "▤", "Getting started"),
        )
    )
    scripts = (
        (
            '<script src="/api/v1/runs/workspace.js" defer></script>'
            '<script src="/api/v1/runs/planning.js" defer></script>'
        )
        if script
        else ""
    )
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{escape(title)} · TestAtlas</title><style>{CSS}</style></head><body>"
        '<a class="skip-link" href="#workspace-content">Skip to content</a>'
        '<aside class="sidebar"><a class="brand" href="/dashboard/runs">'
        '<span class="brand-mark" aria-hidden="true">TA</span>TestAtlas</a>'
        '<p class="workspace-label">Quality workspace</p>'
        f'<nav aria-label="Workspace">{nav}</nav><div class="sidebar-foot">'
        "<strong>Evidence before conclusions</strong>Reviewed tests. Isolated runs. "
        'Results you can inspect.</div></aside><div class="workspace">'
        '<div class="topbar"><span>Workspace / ' + escape(title) + "</span>"
        '<div class="owner"><span>Single-owner workspace</span>'
        '<div class="owner-badge" aria-label="Private workspace">T</div></div></div>'
        f'<main class="content" id="workspace-content" tabindex="-1">{body}'
        '<p class="footer-note">TestAtlas · A saved plan is not an execution result. '
        "Only recorded observations count as results.</p></main></div>" + scripts + "</body></html>"
    )


def badge(status):
    tone = (
        "good"
        if status in {"succeeded", "ready", "passed", "available"}
        else "bad"
        if status in {"failed", "cleanup_hold"}
        else "accent"
        if status in {"running", "queued"}
        else "warn"
        if status == "blocked"
        else ""
    )
    return f'<span class="chip {tone}">{escape(status.replace("_", " "))}</span>'


def table_region_open(label):
    return (
        '<div class="table-scroll" role="region" tabindex="0" '
        f'aria-label="{escape(label, quote=True)}">'
    )


def metrics(items):
    return (
        '<div class="metrics">'
        + "".join(
            f'<div class="metric"><span>{escape(label)}</span><strong>{escape(str(value))}</strong>'
            f"<small>{escape(note)}</small></div>"
            for label, value, note in items
        )
        + "</div>"
    )


def run_header(plan, execution):
    counts = {
        state: sum(item.status == state for item in execution.outcomes) if execution else 0
        for state in ("passed", "failed", "skipped")
    }
    observed = len(execution.outcomes) if execution else 0
    return (
        '<header class="page-heading"><div><div class="eyebrow">Repository workspace</div>'
        f'<h1>{escape(plan.inventory.repository)}</h1><p class="muted">'
        f'<span class="mono">{plan.inventory.commit_sha[:12]}</span> · '
        f"{plan.repository_access} repository · {escape(plan.suite_kind)} suite · "
        f"{badge(execution.status if execution else 'not_run')}"
        '</p></div><div class="actions"><button class="secondary" data-refresh '
        'aria-describedby="run-refresh-help">Refresh status</button>'
        '<a class="button secondary" href="/dashboard/runs">All runs</a>'
        '<span class="help" id="run-refresh-help">Reloading clears request-only inputs.</span>'
        "</div></header>"
        + metrics(
            (
                ("Discovered modules", len(plan.inventory.modules), "Path-backed inventory"),
                (
                    "Inspection pages" if plan.suite_kind == "discovery" else "Selected tests",
                    len(plan.tests),
                    "Saved in this plan",
                ),
                ("Recorded observations", observed, "Latest attempt only"),
                ("Failed observations", counts["failed"], "Not a root-cause verdict"),
            )
        )
        + '<nav class="run-nav" aria-label="Run sections">'
        + "".join(
            f'<a href="#{key}">{label}</a>'
            for key, label in (
                ("overview", "Overview"),
                ("modules", "Modules"),
                ("planning", "Test planning"),
                ("execute", "Execution"),
                ("results", "Results & evidence"),
                ("history", "History"),
            )
        )
        + "</nav>"
    )


def inventory_panel(plan):
    rows = ""
    for module in plan.inventory.modules:
        selected = [test for test in plan.tests if test.module_id == module.module_id]
        rows += (
            f'<tr data-inventory-row data-kind="{module.kind}"><td>'
            f'<a href="{escape(str(module.source_url), quote=True)}">'
            f"{escape(module.source_path)}</a><small>{escape(module.evidence)}</small></td>"
            f"<td>{escape(module.kind.replace('_', ' '))}</td>"
            f"<td>{escape(module.route_path or 'Not inferred')}</td>"
            f"<td>{len(selected)}</td>"
            f"<td>{badge('selected' if selected else 'uncovered')}</td></tr>"
        )
    return (
        '<section class="panel" id="modules"><div class="panel-heading"><h2>Repository modules</h2>'
        "<p>Selected tests are a subset of the discovered inventory.</p></div>"
        '<div class="toolbar"><label>Find a module<input type="search" data-module-search '
        'placeholder="Search source paths or routes"></label>'
        '<label>Module type<select data-module-kind aria-label="Module type">'
        '<option value="all">All module types</option><option value="page">Pages</option>'
        '<option value="api_endpoint">API endpoints</option>'
        '<option value="component">Components</option>'
        '<option value="service">Services</option>'
        '<option value="existing_test">Existing tests</option>'
        "</select></label></div>"
        + table_region_open("Repository module inventory")
        + '<table><caption class="visually-hidden">'
        "Discovered source modules and selected test coverage</caption>"
        "<thead><tr><th>Source module</th>"
        "<th>Type</th><th>Route</th><th>Selected</th><th>Coverage</th></tr></thead>"
        f'<tbody>{rows}</tbody></table></div><p class="muted" data-module-empty hidden>'
        'No modules match your filters.</p><p class="help">Uncovered means no test in this plan '
        "targets that module. Discovery is bounded and may miss routes or behavior.</p></section>"
    )


def home_page(plans, executions, *, before=None, next_before=None):
    completed = sum(bool(entry and entry.outcomes) for entry in executions)
    failed = sum(bool(entry and entry.status == "failed") for entry in executions)
    body = (
        '<header class="page-heading"><div><div class="eyebrow">Test workspace</div>'
        '<h1>From repository to evidence.</h1><p class="lede">Map your modules, review the tests, '
        "and understand what happened in every run.</p></div>"
        '<a class="button secondary" href="/dashboard/workers">View worker status</a></header>'
        + metrics(
            (
                ("Saved runs shown", len(plans), "Up to 50 plans on this page"),
                (
                    "Discovered modules",
                    sum(len(plan.inventory.modules) for plan in plans),
                    "Across the plans shown",
                ),
                ("Runs with observations", completed, "Latest attempt per plan"),
                ("Failed executions", failed, "Latest attempt per plan"),
            )
        )
        + '<section class="panel intake"><div class="intake-grid"><div>'
        '<span class="eyebrow">Start a new analysis</span>'
        "<h2>Your repository.<br>Your test workspace.</h2>"
        '<p class="muted">Start with a public or private GitHub URL. '
        "TestAtlas saves a commit-pinned plan "
        "before any application or test is executed.</p></div>"
        '<form data-repository-intake><label for="repository-url">GitHub repository URL</label>'
        '<div class="input-action"><input id="repository-url" type="url" name="repository_url" '
        'required maxlength="2048" placeholder="https://github.com/owner/repository" '
        'aria-describedby="repository-help"><button type="submit">Analyze repository</button></div>'
        '<p class="help" id="repository-help">Public or request-only private access. '
        "Deployed-URL intake is not available yet.</p>"
        '<label>Repository visibility<select name="repository_access">'
        '<option value="public">Public</option><option value="private">Private</option>'
        "</select></label>"
        + access_fields(intake=True)
        + '<p role="status" aria-live="polite"></p></form></div></section>'
        '<section class="panel"><div class="panel-heading"><h2>Saved run plans</h2>'
        f"<p>{len(plans)} shown · Plans and execution results are kept separate</p></div>"
    )
    if not plans:
        if before is not None:
            body += (
                '<div class="empty-state"><h3>No older saved runs</h3>'
                "<p>This cursor has reached the end of saved history. "
                "Return to the latest runs to start again.</p></div>"
            )
        else:
            body += (
                '<div class="empty-state"><div class="empty-icon" aria-hidden="true">▦</div>'
                "<h3>Your first run starts here</h3><p>Paste a repository URL above to discover "
                "modules and create a saved plan. Your runs will appear here.</p></div>"
            )
    else:
        body += (
            '<p class="help">Search and status filters apply to this page only. '
            "Page navigation resets filters.</p>"
            '<div class="toolbar"><label>Find a run<input type="search" data-run-search '
            'placeholder="Search repository, commit or suite"></label><label>Latest execution'
            '<select data-run-status aria-label="Latest execution">'
            '<option value="all">All statuses</option>'
            + "".join(
                f'<option value="{status}">{status.replace("_", " ").title()}</option>'
                for status in (
                    "not_run",
                    "running",
                    "succeeded",
                    "failed",
                    "blocked",
                    "cancelled",
                    "timed_out",
                )
            )
            + "</select></label></div>"
            + table_region_open("Saved run plans")
            + "<table>"
            '<caption class="visually-hidden">Saved repository plans</caption>'
            "<thead><tr><th>Repository / suite</th><th>Commit</th><th>Setup</th>"
            "<th>Latest execution</th><th>Created</th></tr></thead><tbody>"
        )
        for plan, execution in zip(plans, executions, strict=True):
            status = execution.status if execution else "not_run"
            body += (
                f'<tr data-run-row data-status="{status}"><td>'
                f'<a href="/dashboard/runs/{plan.run_id}">{escape(plan.inventory.repository)}</a>'
                f"<small>{len(plan.tests)} {plan.suite_kind} "
                f"{'pages' if plan.suite_kind == 'discovery' else 'tests'} — "
                f"{execution.status if execution else 'not run'}</small></td>"
                f'<td class="mono">{plan.inventory.commit_sha[:12]}</td>'
                f"<td>{badge(plan.setup.status)}</td><td>{badge(status)}</td>"
                f'<td><time data-local-time datetime="{plan.created_at.isoformat()}">'
                f"{plan.created_at.isoformat()}</time></td></tr>"
            )
        body += (
            '</tbody></table></div><p class="muted" data-run-empty hidden>'
            "No runs match your filters.</p>"
        )
    if before is not None or next_before is not None:
        body += '<nav class="run-nav" aria-label="Saved run pages">'
        if before is not None:
            body += '<a href="/dashboard/runs">Back to latest runs</a>'
        if next_before is not None:
            body += f'<a href="/dashboard/runs?before={next_before}">Older saved runs</a>'
        body += "</nav>"
    body += (
        '<p class="help">Open a run to review verified outcomes and evidence.</p></section>'
        '<div class="flow-grid"><article class="flow-card"><span>Discover</span>'
        "<h3>Understand the scope</h3><p>Inspect source-backed modules and setup blockers. "
        'Uncovered behavior stays visible.</p></article><article class="flow-card">'
        "<span>Review</span><h3>Choose what to test</h3><p>Review source evidence and generated "
        "assertions. Bring your own provider and exact model ID.</p></article>"
        '<article class="flow-card"><span>Verify</span><h3>Inspect the evidence</h3>'
        "<p>Run supported suites on a dedicated worker, then inspect outcomes, artifacts "
        "and comparisons.</p></article></div>"
    )
    return document("Runs & repositories", body)


def test_manifest(plan):
    html = '<section class="panel"><h2>Saved test definitions</h2>'
    if not plan.tests:
        html += "<p>No executable test definitions were selected for this plan.</p>"
    for test in plan.tests:
        html += (
            f"<details><summary>{escape(test.title)} · {test.kind.upper()}</summary>"
            f"<p><code>{escape(test.path)}</code> · "
            f"{escape(test.expectation_basis)} expectation</p>"
            f'<p>{escape(test.expectation)}</p><p class="help">Saved definition only; consult '
            "recorded outcomes for execution results.</p></details>"
        )
    return html + "</section>"


def workers_page(health, audits, pending, diagnostics):
    body = (
        '<header class="page-heading"><div><div class="eyebrow">Execution infrastructure</div>'
        '<h1>Queue &amp; workers</h1><p class="lede">'
        "Contact, reservations and cleanup are separate "
        "observations. Stale contact never releases a worker lock.</p></div>"
        '<button class="secondary" data-refresh>Refresh status</button></header>'
        + metrics(
            (
                ("Queued requests", health.queued_jobs, "Saved and waiting"),
                ("Running jobs", health.running_jobs, "May require worker reconciliation"),
                ("Reporting consumers", health.consumers_reporting, "Contact within 15 seconds"),
                ("Worker slot", health.worker_slot.title(), "One shared execution slot"),
            )
        )
        + status_panel(diagnostics)
        + '<section class="panel" data-worker-poll><div class="panel-heading">'
        f"<h2>Dispatch status</h2>{badge(health.dispatch_state)}</div>"
        f'<p class="callout">{escape(health.explanation)}</p>'
        f"<p>Owner contact: <strong>{escape(health.owner_contact.replace('_', ' '))}</strong>. "
        f"Clock warning: {str(health.clock_warning).lower()}.</p>"
        '<p class="help">Observed at '
        f'<time data-local-time datetime="{health.observed_at.isoformat()}">'
        f"{health.observed_at.isoformat()}</time>. This page refreshes while idle.</p>"
        '<a href="/api/v1/runs/queue/status">Inspect private status JSON</a></section>'
        '<div class="split"><section class="panel"><h2>How dispatch works</h2>'
        "<p>The API saves a request. A dedicated worker claims it and executes supported tests "
        "in isolated containers. The API process does not run repository commands.</p>"
        "<p>Use a run workspace to queue or cancel a request. Credentialed executions use the "
        "immediate execution controls; the queue does not store test secrets.</p>"
        '<a href="/dashboard/runs">Open saved runs</a></section>'
        '<section class="panel"><h2>Recovery stays explicit</h2>'
        "<p>Interrupted attempts retain their lock. Stop workers and use the reviewed offline "
        "reconciliation command for newly bound attempts. Running containers are never removed "
        'by recovery.</p><a href="/dashboard/guide#workers">Worker and recovery guide</a>'
        '</section></div><section class="panel"><h2>Recovery audit</h2>'
        '<p class="muted">The latest 20 completed operator reconciliations. '
        "No recovery operation can be applied from this page.</p>"
    )
    if not audits:
        body += (
            '<div class="empty-state"><h3>No recoveries recorded</h3>'
            "<p>Completed operator cleanup audits will appear here.</p></div>"
        )
    for entry in audits:
        body += (
            f"<details><summary>Attempt {escape(entry['attempt_id'])} · "
            f"{escape(entry['reason'])}</summary><p>Previous status: "
            f"{escape(entry['previous_status'])}. Previous reason: "
            f"{escape(entry['previous_reason'] or 'none')}.</p><p>Containers removed: "
            f"{len(entry['removed_container_ids'])}. Recorded: {escape(entry['occurred_at'])}.</p>"
            f'<p class="mono">Proof digest: {escape(entry["proof_digest"])}</p></details>'
        )
    body += '</section><section class="panel"><h2>Active queue requests</h2>'
    body += '<p class="help">Up to 100 queued/running requests, oldest first.</p>'
    if not pending:
        body += "<p>No active queue requests.</p>"
    else:
        body += (
            table_region_open("Active execution requests")
            + '<table><caption class="visually-hidden">'
            "Active queued and running execution requests</caption>"
            "<thead><tr><th>Repository</th><th>Status</th>"
            "<th>Job</th><th>Cancellation</th></tr></thead><tbody>"
        )
        for job, repository in pending:
            action = (
                "Cancellation requested"
                if job.cancel_requested
                else f'<button class="secondary" data-worker-job="{job.job_id}" '
                f'data-worker-run="{job.run_id}">Request cancellation</button>'
            )
            body += (
                f'<tr><td><a href="/dashboard/runs/{job.run_id}">{escape(repository)}</a>'
                f'</td><td>{badge(job.status)}</td><td class="mono">{job.job_id}</td>'
                f"<td>{action}</td></tr>"
            )
        body += "</tbody></table></div>"
    body += '<p role="status" aria-live="polite"></p></section>'
    return document("Queue & workers", body, active="workers")


def guide_page():
    body = (
        '<header><div class="eyebrow">Getting started</div>'
        "<h1>A clear path to verified results.</h1>"
        '<p class="lede">Use the workspace for the features available today. '
        "Setup readiness, generated tests and recorded results "
        "each mean different things.</p></header>"
        '<section class="panel"><h2>Start from a repository</h2><ol>'
        "<li>Open Runs &amp; repositories and paste a public GitHub URL.</li>"
        "<li>Inspect the pinned commit, discovered modules, selected smoke tests "
        "and setup blockers.</li>"
        "<li>Use Test planning to analyze source and review deterministic proposals.</li>"
        "<li>Optionally choose your provider, exact model ID and request-only key. "
        "Source-sharing consent is required before calling that provider.</li>"
        "<li>Review supported assertions and create a new executable run.</li>"
        "<li>Start or queue execution, then inspect observed outcomes and private evidence.</li>"
        '</ol><a class="button" href="/dashboard/runs">Open test workspace</a></section>'
        '<section class="panel"><h2>What is supported today?</h2><div class="flow-grid">'
        '<article class="flow-card"><h3>Applications</h3><p>Single-root npm/Vite and declared '
        "Express profiles, using approved images and offline dependencies. Express can declare "
        "one exact-version ephemeral Redis dependency.</p></article>"
        '<article class="flow-card"><h3>Tests</h3><p>Python/Playwright UI and API smoke checks, '
        "reviewed UI journeys, supported GET contracts and declared API resource workflows. "
        "Automatic workflow inference is incomplete.</p></article>"
        '<article class="flow-card"><h3>AI providers</h3><p>Native OpenAI, Anthropic and Google, '
        "plus operator-approved compatible endpoints. Enter the exact supported model ID. "
        "Keys are request-only; no saved-key vault is available.</p></article></div>"
        '<p class="callout warning">Remembered GitHub connections, deployed-URL intake, arbitrary '
        "frameworks and general multi-service orchestration are not available yet.</p></section>"
        '<section class="panel" id="workers"><h2>Workers and recovery</h2>'
        "<p>Execution is disabled until a dedicated isolated backend is configured. "
        "An unconfigured request records a blocker instead of running on the API host.</p>"
        "<p>Deployment probes: public <code>/health/live</code> checks the API process. "
        'Owner-authenticated <a href="/health/ready">API storage readiness</a> checks '
        "existing private storage without writes or repairs. It does not verify test execution, "
        "worker admission or full database integrity.</p>"
        "<p>Run the configured execution worker with <code>--queue</code> to consume saved "
        "credential-free jobs. The worker and API share the same Supabase workspace.</p>"
        "<p>For an interrupted attempt, stop all workers, preview cleanup with "
        "<code>python -m testatlas.sandbox.reconcile --database DATABASE --attempt-id UUID</code>, "
        "then review the proof digest before explicitly applying the offline command.</p>"
        "<p>Older attempts without daemon bindings and running containers are not recoverable "
        "through this command. Independent production sandbox security review "
        "is still required.</p>"
        '<div class="actions"><a class="button secondary" href="/dashboard/workers">'
        'Check worker status</a><a href="/docs">Developer API reference</a></div></section>'
        '<section class="panel"><h2>Reading your results</h2><p>Generated means saved in a plan. '
        "Not run and blocked are not passes. Browser inspection captures observations; it is not "
        "a functional test pass. Failure explanations cite stored evidence and keep causes "
        "unconfirmed. Comparisons directly compare only unchanged reviewed checks.</p>"
        "<p>Credentialed runs intentionally omit raw screenshots, traces and response bodies. "
        "Download links remain authenticated and evidence may contain "
        "sensitive application data.</p></section>"
    )
    return document("Getting started", body, active="guide")


def setup_details(plan):
    setup = plan.setup
    values = (
        ("Profile", setup.profile),
        ("Runtime", setup.runtime_version),
        ("Package manager", setup.package_manager),
        ("Application port", setup.port),
        ("Readiness path", setup.health_check_path),
        ("Install", setup.install_command),
        ("Build", setup.build_command),
        ("Start", setup.start_command),
    )
    html = "<details><summary>Setup profile and source evidence</summary><dl>"
    for label, value in values:
        shown = escape(str(value)) if value is not None else "Not inferred"
        html += f"<dt>{label}</dt><dd><code>{shown}</code></dd>"
    html += "</dl>"
    for item in setup.evidence:
        html += (
            f"<p><strong>{escape(item.field)}</strong>: {escape(item.value)}"
            f'<br><span class="muted">{escape(item.source_path)} · '
            f"{item.confidence} confidence</span></p>"
        )
    return html + "</details>"


def outcome_card(test, outcome, execution, run_id):
    values = [
        ("Actual HTTP status", outcome.actual_http_status or "unavailable"),
        ("Error", outcome.error_code or "none"),
        ("Duration", f"{outcome.duration_ms} ms"),
    ]
    if test.kind == "ui":
        values += [
            ("Visible body", outcome.body_visible),
            ("Browser controls captured", outcome.dom_controls_found),
            ("UI actions completed", outcome.ui_actions_completed),
            ("Journey steps completed", outcome.ui_steps_completed),
            ("UI assertions passed", outcome.ui_assertions_passed),
            ("UI failure", outcome.ui_failed_step or "none"),
        ]
    else:
        values += [
            ("API workflow steps completed", outcome.api_steps_completed),
            ("API workflow failure", outcome.api_failed_step or "none"),
            ("Last workflow HTTP status", outcome.api_last_http_status),
            (
                "Resource cleanup response",
                f"{outcome.api_cleanup_status} (HTTP {outcome.api_cleanup_http_status})",
            ),
        ]
    if test.response_shape is not None or outcome.json_shape_matches is not None:
        values += [
            ("JSON shape matches", outcome.json_shape_matches),
            ("JSON failure", outcome.json_error_path or "none"),
        ]
    html = (
        '<details class="outcome-card">'
        f"<summary>{escape(test.title)} — {outcome.status}</summary>"
        f"<p>Expected ({test.expectation_basis}): {escape(test.expectation)}.</p>"
        '<ul class="outcome-observations">'
        + "".join(
            f"<li>{label}: {escape(str(value)) if value is not None else 'unavailable'}</li>"
            for label, value in values
        )
        + "</ul>"
    )
    for artifact in execution.artifacts:
        if artifact.relative_path.startswith(test.test_id + "/"):
            url = (
                f"/api/v1/runs/{run_id}/executions/{execution.attempt_id}/artifacts/"
                f"{artifact.artifact_id}"
            )
            if artifact.media_type == "image/png":
                html += (
                    f'<figure><img class="evidence-image" loading="lazy" src="{url}" '
                    f'alt="Recorded screenshot for {escape(test.title, quote=True)}">'
                    f'<figcaption><a href="{url}">{escape(artifact.relative_path)}</a>'
                    "</figcaption></figure>"
                )
            else:
                html += f'<p><a href="{url}">{escape(artifact.relative_path)}</a></p>'
    return html + (
        '<p class="help">An assertion failure is an observed result, '
        "not a confirmed root cause.</p></details>"
    )
