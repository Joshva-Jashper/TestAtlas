"""Accessible account entry and a bearer-authenticated personal saved-plan workspace."""

from testatlas.web.account_theme import ACCOUNT_THEME
from testatlas.web.workspace import CSS


def oauth_callback_page():
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>Complete sign-in · TestAtlas</title><style>"
        + CSS
        + ".callback-shell{max-width:560px;margin:64px auto;padding:24px}"
        ".callback-shell h1{font-size:28px}.callback-shell p{line-height:1.6}"
        '</style></head><body><main class="callback-shell panel">'
        "<p>TestAtlas / Account</p><h1>Complete sign-in</h1>"
        '<p id="callback-status" role="status" aria-live="polite">'
        "Return to the original sign-in tab to continue.</p>"
        '<p><a href="/login">Open sign-in</a></p></main>'
        '<script src="/assets/oauth-callback.js" defer></script></body></html>'
    )


def account_page(*, register=False):
    mode = "register" if register else "login"
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>Your account · TestAtlas</title><style>"
        + CSS
        + """
.auth-shell{max-width:1120px;margin:64px auto;padding:32px;display:grid;
grid-template-columns:minmax(0,1.1fr) minmax(0,1fr);gap:64px;align-items:start}
.auth-shell>section{min-width:0}.auth-shell .panel{margin:0;padding:32px}
.auth-shell .account-intro{padding:32px 0}.account-intro h1{font-size:40px;
max-width:520px;line-height:1.15;margin:24px 0;letter-spacing:-.02em;font-weight:500}
.account-wordmark{font-size:18px;font-weight:600;margin:0;color:var(--ink)}
.account-note{color:var(--muted);font-size:13px;line-height:1.6;max-width:72ch}
.account-principle{border-left:2px solid var(--accent);padding-left:16px;margin-top:32px}
.auth-shell fieldset{min-width:0;margin:24px 0;border:1px solid var(--line);
border-radius:8px;padding:16px;background:#f7f8fa}
.auth-shell legend{font-weight:500;padding:0 8px;color:var(--ink)}
.auth-shell input,.auth-shell select{width:100%;box-sizing:border-box}
.auth-shell input[type=checkbox]{width:18px;flex:none}
.auth-shell label{display:block;margin:16px 0 8px;font-size:14px}
.auth-shell label:has(input[type=checkbox]){display:flex;gap:8px;align-items:flex-start;
font-weight:400;line-height:1.6}
.auth-shell input[type=checkbox]{margin:4px 0 0}
.auth-shell pre{white-space:pre-wrap;overflow-wrap:anywhere;max-height:320px;overflow:auto;
background:#f1f3f6;padding:16px;border-radius:4px;font-size:13px;line-height:1.6}
.source-case,#source-evidence,#execution-result{overflow-wrap:anywhere}
.source-case{border-top:1px solid var(--line);padding:16px 0}
.auth-shell [hidden]{display:none!important}.auth-shell ul{padding-left:20px;overflow-wrap:anywhere}
.auth-shell button{margin:8px 8px 8px 0;max-width:100%;overflow-wrap:anywhere}
.auth-shell button[type=button],.auth-shell .row-action{background:#fff;
color:var(--ink);border-color:#c9d1dc}
.auth-shell button[type=button]:hover,.auth-shell .row-action:hover{background:#eef2f6;
border-color:#a8b3c2;color:#202733}
.password-input{display:block;position:relative}
.auth-shell .password-input input{padding-right:52px}
.auth-shell .password-toggle{position:absolute;right:2px;top:50%;transform:translateY(-50%);
width:44px;height:44px;padding:10px;margin:0;background:transparent;border:0}
.password-toggle svg{display:block;pointer-events:none}
.password-toggle .eye-slash[hidden]{display:none}
.auth-shell .password-toggle:focus-visible{outline:2px solid var(--accent);outline-offset:-3px}
.auth-shell #queue-tests,.auth-shell #analyze-source{background:var(--accent);color:#fff;
border-color:var(--accent)}
.auth-shell #queue-tests:hover,.auth-shell #analyze-source:hover{background:#173da6}
#account-status{color:#526072;font-size:14px;margin:0 0 24px;line-height:1.6}
#personal-workspace>h2{font-size:28px;margin:0 0 16px}
#plan-form{border-top:1px solid var(--line);padding-top:24px;margin:24px 0;max-width:720px}
#personal-plans,#execution-jobs,#execution-history{list-style:none;padding:0;margin:16px 0 24px}
#personal-plans>li,#execution-jobs>li,#execution-history>li{border-bottom:1px solid var(--line);
padding:16px 0;min-width:0;line-height:1.6}
.repository-name{display:block;font-size:16px;font-weight:500;margin-bottom:8px;
color:var(--ink);overflow-wrap:anywhere}
.row-actions{display:flex;flex-wrap:wrap;gap:8px}.auth-shell .row-actions button{margin:0}
#source-review,#execution-workspace{border-top:1px solid var(--line);margin-top:32px;
padding-top:32px}
#source-heading,#execution-heading{font-size:24px;margin:0 0 16px}
#source-summary,.identity-stamp{font-family:var(--mono);font-size:12px;color:#526072;
line-height:1.8;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
#source-evidence details{border:1px solid var(--line);padding:16px;margin:16px 0;border-radius:8px}
#source-evidence summary{font-size:14px;font-weight:500}
#execution-result{border-top:1px solid var(--line);padding-top:24px;margin-top:24px}
#execution-result h4{font-size:20px;margin:8px 0 16px}
#execution-explanation{border-left:2px solid #c5cedb;padding-left:16px;margin-top:24px}
#execution-explanation h5{font-size:16px;margin:24px 0 8px}
#failure-ai-status{font-size:14px;line-height:1.6;color:var(--muted)}
#failure-ai-workspace{margin-top:20px;overflow-wrap:anywhere}
#failure-ai-workspace h5{font-size:18px;margin:20px 0 12px}
#failure-ai-workspace fieldset p{font-size:14px;line-height:1.65}
#failure-ai-ranking:empty{display:none}
#failure-ai-ranking{border:1px solid var(--line);border-left:3px solid #93aedc;
background:#f8faff;border-radius:8px;padding:16px;margin:20px 0}
#failure-ai-ranking p{font-size:14px;line-height:1.65}
#execution-history-status,#source-status,#execution-status{font-size:14px;color:#526072;
line-height:1.6;margin:16px 0}
body.workspace-open .auth-shell{display:block;max-width:1480px;margin:0 auto;padding:32px}
body.workspace-open .account-intro{padding:0 0 24px;border-bottom:1px solid var(--line);
margin-bottom:24px;display:flex;gap:32px;justify-content:space-between;align-items:center}
body.workspace-open .account-intro h1{display:none}
body.workspace-open .account-intro>p:not(.account-wordmark){max-width:560px;margin:0}
body.workspace-open .account-intro .account-principle{display:none}
body.workspace-open .auth-shell>.panel{padding:32px}
@media(min-width:1000px){body.workspace-open #personal-workspace{position:relative}
body.workspace-open #sign-out{position:absolute;right:0;top:-8px}}
@media(max-width:680px){.auth-shell{grid-template-columns:minmax(0,1fr);margin:16px auto;
padding:16px;gap:24px}.auth-shell .account-intro{padding:8px 0}.account-intro h1{font-size:32px;
margin:16px 0}.auth-shell .panel{padding:20px}.account-principle{margin-top:16px}
body.workspace-open .auth-shell{padding:16px}body.workspace-open .auth-shell>.panel{padding:16px}
body.workspace-open .account-intro{display:block;padding-bottom:16px}
body.workspace-open .account-intro>p:not(.account-wordmark){margin-top:12px}}

/* The account and workspace share a visual language, not a single form layout. */
body{background:#f3f5f8}
body>a[href="#account-content"]{position:absolute;left:16px;top:-60px;z-index:10;
background:white;padding:12px;border:1px solid var(--accent);border-radius:6px}
body>a[href="#account-content"]:focus{top:12px}
.auth-shell{max-width:1240px;margin:56px auto;gap:80px;align-items:center}
.account-wordmark{display:flex;align-items:center;gap:12px;font-size:20px;letter-spacing:-.03em}
.atlas-mark{display:inline-grid;place-items:center;width:36px;height:36px;border-radius:10px;
background:var(--ink);color:white;flex:none;box-shadow:0 3px 0 #c7d1e2}
.atlas-mark svg{width:24px;height:24px}
.account-intro h1{font-size:clamp(36px,4vw,52px);line-height:1.08;letter-spacing:-.045em;
font-weight:600;margin:36px 0 24px}
.account-intro>p:not(.account-wordmark){max-width:48ch;line-height:1.7;color:var(--muted)}
.auth-shell>.panel{border:1px solid #d3dce8;border-radius:18px;
box-shadow:0 16px 48px #2027330a,0 2px 4px #20273304}
.auth-shell #account-status{background:transparent;border:0;padding:0;margin-bottom:24px;
font-family:var(--mono);font-size:12px;letter-spacing:.02em}
#account-forms h2{font-size:28px;letter-spacing:-.025em;margin:0 0 24px;font-weight:600}
#account-forms form>button{width:100%;margin-top:24px}
#oauth-options{border-bottom:1px solid var(--line);padding-bottom:20px;margin-bottom:24px}
#oauth-options>p{font-size:13px;color:var(--muted);line-height:1.6}
.auth-shell #oauth-providers button{min-height:44px;font-size:14px;padding:10px 14px}
#account-forms form>p{font-size:14px;text-align:center}
#account-forms>.account-note{border-top:1px solid var(--line);padding-top:20px;margin-top:24px}
.workflow-illustration{margin:32px 0;max-width:470px;background:#fff;border:1px solid #d3dce8;
border-radius:12px;box-shadow:0 8px 24px #20273305;overflow:hidden}
.workflow-caption{font:11px var(--mono);letter-spacing:.1em;text-transform:uppercase;
padding:14px 20px;border-bottom:1px solid var(--line);color:var(--muted)}
.workflow-step{display:flex;gap:16px;align-items:center;padding:16px 20px;position:relative}
.workflow-step+.workflow-step{border-top:1px solid #edf0f5}
.workflow-step>span{font:12px var(--mono);color:var(--accent);border:1px solid #c9d6f2;
background:#f2f6ff;width:32px;height:32px;display:grid;place-items:center;border-radius:8px;flex:none}
.workflow-step strong{display:block;font-size:14px;font-weight:600}
.workflow-step small{display:block;color:var(--muted);font-size:12px;margin-top:3px}
.account-principle{border:0!important;padding:0!important;font-size:12px;max-width:52ch!important}
.workspace-label{font:11px var(--mono);letter-spacing:.12em;text-transform:uppercase;
color:var(--muted)}
body.workspace-open .auth-shell{max-width:1560px;padding:0 40px 48px}
body.workspace-open .account-intro{margin:0 -40px 32px;padding:24px 40px;background:#fff;
border-bottom:1px solid #d3dce8;gap:24px}
body.workspace-open .account-intro>p:not(.account-wordmark){font-size:13px;max-width:440px}
body.workspace-open .workflow-illustration{display:none}
body.workspace-open .auth-shell>.panel{background:transparent;border:0;padding:0;box-shadow:none}
body.workspace-open #account-status{display:flex;align-items:center;gap:8px;margin:0 0 20px}
body.workspace-open #account-status:before{content:"";width:6px;height:6px;background:#73839b;
border-radius:50%;flex:none}
#personal-workspace>h2{font-size:32px;font-weight:600;letter-spacing:-.035em;margin:0}
.workspace-intro{font-size:14px;line-height:1.6;color:var(--muted);margin:8px 0 28px}
#plan-form,.plan-collection{background:#fff;border:1px solid #d3dce8;border-radius:12px;
padding:24px;min-width:0;margin:0;max-width:none;box-shadow:0 3px 10px #20273303}
#plan-form{border-top:3px solid var(--accent)}
#plan-form h3,.plan-collection h3{font-size:19px;letter-spacing:-.025em;margin:8px 0;
font-weight:600}
.section-description{font-size:13px;color:var(--muted);line-height:1.6;margin:0 0 24px}
.collection-heading{display:flex;justify-content:space-between;gap:16px;align-items:center}
.auth-shell .collection-heading button{margin:0;font-size:13px;padding:8px 12px}
#personal-plans{margin:20px 0 0;display:grid;gap:12px}
#personal-plans>li{border:1px solid var(--line);border-left:3px solid #b9c9e7;
border-radius:8px;padding:20px;background:#fcfdff}
.repository-name{font-size:17px;font-weight:600;letter-spacing:-.015em;margin:0 0 8px}
.repository-meta{font:11px var(--mono);color:var(--muted);margin:0 0 16px;
overflow-wrap:anywhere;line-height:1.7}
.repository-badge{display:inline-block;font:11px var(--mono);background:#edf2fa;color:#415575;
padding:3px 7px;border-radius:4px;margin-bottom:12px}
.auth-shell .row-actions button{font-size:12px;min-height:36px;padding:8px 10px;border-radius:6px}
#source-review,#execution-workspace{border:1px solid #d3dce8;border-radius:12px;margin-top:28px;
padding:28px;background:#fff;box-shadow:0 3px 10px #20273303;min-width:0}
.dossier-label{font:11px var(--mono);letter-spacing:.1em;text-transform:uppercase;
color:var(--accent);margin:0 0 12px;display:flex;align-items:center;gap:12px}
.dossier-label:after{content:"";height:1px;background:#dce4f2;flex:1}
#source-heading,#execution-heading{font-size:28px;letter-spacing:-.03em;font-weight:600}
.auth-shell pre{background:#202b3c;color:#e2eaf8;border-left:3px solid #789ee9;
border-radius:6px;padding:20px;font-size:12px;line-height:1.8}
#source-summary:not(:empty){background:#f4f6fa;padding:16px;
border:1px solid var(--line);border-radius:6px}
#source-evidence details{background:#fbfcfe;border-radius:8px}
#source-evidence summary{cursor:pointer;line-height:1.6}
.source-case{border:1px solid var(--line);border-left:3px solid #93aedc;border-radius:6px;
padding:20px;margin-top:16px;background:#fcfdff}
#execution-jobs>li,#execution-history>li{padding:16px;border:1px solid var(--line);
border-radius:6px;margin:8px 0;background:#fbfcfe;font-size:14px}
#execution-result:empty{display:none}
#execution-compare-form{border-top:1px solid var(--line);padding-top:24px;margin-top:24px}
#execution-compare-form label{min-width:0}
#execution-compare-form select{min-width:0;max-width:100%}
#execution-comparison{overflow-wrap:anywhere}
#comparison-workspace h4{font-size:22px;font-weight:600;letter-spacing:-.02em}
#execution-comparison p{font-size:14px;line-height:1.65}
#execution-comparison .comparison-identities{display:grid;
grid-template-columns:repeat(2,minmax(0,1fr));gap:16px;margin:20px 0}
#execution-comparison .comparison-identities>section{background:#f4f6fa;
border:1px solid var(--line);border-radius:8px;padding:16px;min-width:0}
#execution-comparison .identity-stamp{font:12px var(--mono);line-height:1.8;white-space:pre-line}
#execution-comparison .comparison-counts{display:flex;flex-wrap:wrap;gap:8px;margin:20px 0}
#execution-comparison .comparison-counts p{margin:0;padding:8px 12px;
background:#edf2fa;border-radius:6px;font-weight:500}
#execution-comparison details{padding:12px 16px;border:1px solid var(--line);
border-radius:6px;margin:16px 0;color:var(--muted);font-size:13px}
#execution-comparison summary{cursor:pointer}
#execution-comparison>ul{list-style:none;padding:0}
#execution-comparison>ul>li{border:1px solid var(--line);border-left:3px solid #93aedc;
padding:16px;border-radius:6px;margin:12px 0;background:#fcfdff}
#execution-comparison h5{font-size:16px;margin:0 0 12px}
@media(max-width:680px){#execution-comparison .comparison-identities{
grid-template-columns:minmax(0,1fr)}}
#execution-result{border:1px solid #c5d3eb;border-top:3px solid var(--accent);border-radius:8px;
padding:24px;background:#f8faff}
#execution-result h4{font-size:28px;font-weight:600;letter-spacing:-.03em}
#execution-result>.identity-stamp{border-bottom:1px solid #d9e2f2;padding-bottom:16px}
#execution-result>.outcome-row{padding:14px 0;margin:0;border-bottom:1px solid #d9e2f2;
font-size:14px;line-height:1.6}
#personal-storage{grid-column:1/-1;border:1px solid #d9e2f2;border-radius:8px;
padding:20px 24px;margin:24px 0;background:#fff}
#personal-storage>summary{font-size:16px;font-weight:600;cursor:pointer}
#personal-storage .account-note{max-width:76ch}
.storage-values{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:16px;
margin:20px 0 12px}.storage-values dt{font-size:12px;text-transform:uppercase;color:#526072}
.storage-values dd{margin:4px 0 0;font-size:20px;font-weight:600;overflow-wrap:anywhere}
#storage-observation meter{display:block;width:100%;height:12px;accent-color:var(--accent)}
#storage-observation time{display:block;font-size:12px;color:#526072;margin:8px 0}
#storage-status{font-size:14px}
#plan-inspection{min-width:0;border-top:3px solid var(--accent);border-radius:8px;
padding:24px;margin-top:24px;background:#fff;grid-column:1/-1}
#inspection-heading{font-size:28px;margin:8px 0 16px;letter-spacing:-.025em}
#inspection-content{overflow-wrap:anywhere}
#inspection-content>h4{font-size:24px;margin:24px 0 12px}
#inspection-content>details{border:1px solid var(--line);border-radius:8px;
padding:16px;margin:16px 0}
#inspection-content summary{font-weight:600;cursor:pointer}
.inspection-metrics{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:16px;
padding:20px 0;margin:16px 0;border-top:1px solid var(--line);border-bottom:1px solid var(--line)}
.inspection-metrics dt{font-size:13px;color:var(--muted)}
.inspection-metrics dd{margin:4px 0 0;font-size:32px;font-weight:600;
font-variant-numeric:tabular-nums}
.inspection-facts{display:grid;grid-template-columns:minmax(120px,.3fr) minmax(0,1fr);gap:8px 20px}
.inspection-facts dt{color:var(--muted)}.inspection-facts dd{margin:0}
.inspection-filters{display:grid;grid-template-columns:minmax(0,1fr) minmax(180px,.5fr);
gap:16px;align-items:end}
#inspection-modules{list-style:none;padding:0;margin:16px 0}
#inspection-modules>li{padding:20px 0;border-top:1px solid var(--line)}
#inspection-modules>li>p{font-size:13px;color:var(--muted);margin:8px 0}
.inspection-module{border:0;padding:0;margin:0}
.inspection-module>summary{font-family:var(--mono);font-size:14px;overflow-wrap:anywhere}
.inspection-module>p{font-size:14px;color:var(--muted)}
.inspection-check{border-left:3px solid #b8c9ea;background:#f8faff;padding:16px;margin:20px 0}
.inspection-check h5{font-size:17px;font-weight:600;margin:0 0 12px}
.inspection-check>details{margin-top:16px}.inspection-check pre{margin-bottom:0}
.inspection-bar{display:flex;width:100%;height:8px;background:#eef2f6;border-radius:4px;overflow:hidden;margin-top:16px}
.inspection-not_run{background:#7792c4}.inspection-blocked{background:#b18a4c}
@media(max-width:680px){#plan-inspection{padding:16px}
.inspection-metrics,.inspection-filters,.inspection-facts{grid-template-columns:minmax(0,1fr)}
.inspection-metrics{gap:12px}.inspection-metrics>div{display:flex;align-items:baseline;
justify-content:space-between;gap:12px}
.inspection-metrics dd{font-size:26px}.inspection-facts{gap:4px}
.inspection-facts dd{margin-bottom:8px}
.inspection-check{padding:12px}.inspection-check pre{padding:12px;font-size:11px}}
#evidence-retention{padding:20px;background:#fff;margin-top:20px}
#evidence-retention>summary{font-size:18px;font-weight:600}
#evidence-retention fieldset{border:0;padding:0;margin:16px 0;min-width:0}
#retention-preview:not(:empty){padding:12px;margin:16px 0;background:#f1f5fb;
border-left:3px solid var(--accent)}
#retention-preview .identity-stamp{overflow-wrap:anywhere}
#evidence-retention button[type=submit]{background:#923c35;color:#fff;border-color:#923c35}
@media(max-width:680px){#personal-storage{padding:16px}
.storage-values{grid-template-columns:1fr;gap:12px}
.storage-values dd{font-size:18px}#evidence-retention{padding:12px}}
@media(min-width:1000px){#personal-workspace{display:grid;
grid-template-columns:minmax(280px,.7fr) minmax(0,1.3fr);gap:0 28px;align-items:start}
#personal-workspace>h2,#personal-workspace>.workspace-intro,
#source-review,#execution-workspace{grid-column:1/-1}
#personal-workspace>#sign-out{right:0;top:-4px}
#plan-form{grid-column:1}.plan-collection{grid-column:2}}
@media(max-width:999px){.plan-collection{margin-top:20px}
#personal-workspace>#sign-out{margin:8px 0 24px}.workspace-intro{margin-bottom:16px}}
@media(max-width:680px){.auth-shell{margin:16px auto;gap:24px;padding:20px}
.auth-shell .account-intro{padding:0}.account-intro h1{font-size:36px;margin:28px 0 20px}
.workflow-illustration{margin:24px 0}.workflow-step{padding:12px 16px}
body.workspace-open .auth-shell{padding:0 16px 32px}
body.workspace-open .account-intro{margin:0 -16px 24px;padding:20px 16px}
body.workspace-open .account-intro>p:not(.account-wordmark){font-size:12px}
body.workspace-open .auth-shell>.panel{padding:0}
#plan-form,.plan-collection,#source-review,#execution-workspace{padding:20px}
#personal-workspace>h2{font-size:28px}.collection-heading{align-items:flex-start;flex-wrap:wrap}
#personal-plans>li{padding:16px}.row-actions{gap:6px}#execution-result{padding:16px}
#source-heading,#execution-heading{font-size:25px}.account-wordmark{font-size:19px}
#execution-workspace{padding:16px}#execution-result{padding:12px}
#execution-explanation{border-left:0;padding-left:0}
#failure-ai-ranking{padding:12px}#failure-ai-workspace fieldset{padding:12px}
#failure-ai-workspace pre{padding:12px;font-size:11px}}
"""
        + ACCOUNT_THEME
        + """</style></head><body data-account-mode="""
        + '"'
        + mode
        + '"'
        + """>
<a href="#account-content">Skip to account</a><main class="auth-shell" id="account-content">
<section class="account-intro">
<p class="account-wordmark"><span class="atlas-mark" aria-hidden="true">
<svg viewBox="0 0 24 24" fill="none"><path d="M4 17V7l8-3 8 3v10l-8 3-8-3Z"
stroke="currentColor" stroke-width="1.4"/><path d="m8 12 3 3 5-6" stroke="currentColor"
stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg></span>TestAtlas</p>
<h1>Know what<br>you’re testing.</h1>
<p>Map your repository, review the expectations and follow each test to its recorded evidence.</p>
<div class="workflow-illustration" aria-label="The TestAtlas workflow">
<div class="workflow-caption">The evidence trail</div>
<div class="workflow-step"><span>01</span><div><strong>Pin the source</strong>
<small>A repository. A specific commit.</small></div></div>
<div class="workflow-step"><span>02</span><div><strong>Review the expectations</strong>
<small>Trace each check to its source evidence.</small></div></div>
<div class="workflow-step"><span>03</span><div><strong>Inspect recorded outcomes</strong>
<small>Execution history, artifacts and explanations.</small></div></div></div>
<p class="account-note account-principle">Evidence before conclusions.<br>
A saved plan is not a passed test. Review the source, then inspect the recorded outcome.</p>
</section><section class="panel"><p id="account-status" role="status" aria-live="polite">
Loading account…</p><noscript>JavaScript is required to sign in.</noscript>
<div id="account-forms">
<div id="oauth-options" hidden><p>Sign in through your provider in a separate window.</p>
<div id="oauth-providers" class="row-actions"></div>
<button type="button" id="cancel-oauth" hidden>Cancel provider sign-in</button></div>
<form id="login-form" method="post"><h2>Sign in</h2>
<label>Email<input type="email" name="email" required maxlength="254"
autocomplete="username"></label>
<label>Password<input type="password" name="password" required maxlength="256"
autocomplete="current-password"></label>
<button disabled>Sign in</button><p><button type="button" id="forgot-password" disabled hidden>
Forgot password?</button></p><p>New here? <a href="/register">Create an account</a></p></form>
<form id="register-form" method="post" hidden><h2>Create an account</h2>
<label>Email<input type="email" name="email" required maxlength="254"
autocomplete="email"></label>
<label>Password<input type="password" name="password" required minlength="12" maxlength="256"
autocomplete="new-password"></label>
<label>Confirm password
<input type="password" name="confirmation" required minlength="12" maxlength="256"
autocomplete="new-password"></label>
<button disabled>Create account</button>
<p>Already registered? <a href="/login">Sign in</a></p></form>
<form id="recovery-request-form" method="post" hidden><h2>Reset your password</h2>
<p>Enter your account email to request a password reset link.</p>
<label>Email<input type="email" name="email" required maxlength="254"
autocomplete="email"></label><button disabled>Send reset email</button>
<p><a href="/login">Back to sign in</a></p></form>
<section id="recovery-confirm" hidden><h2>Continue password reset</h2>
<p>Continue only if you requested this password reset for your account.</p>
<button type="button" id="verify-recovery" disabled>Continue password reset</button>
<p><a href="/login">Cancel and sign in</a></p></section>
<form id="recovery-password-form" method="post" hidden><h2>Choose a new password</h2>
<label>New password<input type="password" name="password" required minlength="12"
maxlength="256" autocomplete="new-password"></label>
<label>Confirm new password<input type="password" name="confirmation" required minlength="12"
maxlength="256" autocomplete="new-password"></label>
<button disabled>Save new password</button><p><a href="/login">Cancel and sign in</a></p></form>
<p class="account-note">Your session stays in this tab. Reloading requires signing in again.</p>
</div><section id="personal-workspace" hidden>
<aside class="workspace-sidebar" aria-label="Workspace sidebar">
<div class="sidebar-brand"><span class="qa-symbol" aria-hidden="true">✓</span>
<div><strong>TestAtlas</strong><small>QA workspace</small></div></div>
<p class="sidebar-label">BUILD YOUR TEST RUN</p>
<nav class="workspace-navigation" aria-label="Repository workflow">
<button type="button" data-workflow="library" aria-current="step" aria-controls="plan-form">
<span aria-hidden="true">01</span>Repositories</button>
<button type="button" data-workflow="modules" aria-controls="plan-inspection" disabled>
<span aria-hidden="true">02</span>Module map</button>
<button type="button" data-workflow="model" aria-controls="source-review model-start">
<span aria-hidden="true">03</span>Model &amp; API key</button>
<button type="button" data-workflow="design" aria-controls="source-review" disabled>
<span aria-hidden="true">04</span>Generate tests</button>
<button type="button" data-workflow="execution" aria-controls="execution-workspace" disabled>
<span aria-hidden="true">05</span>Run &amp; evidence</button>
<button type="button" data-workflow="storage" aria-controls="personal-storage">
<span aria-hidden="true">06</span>Evidence storage</button></nav>
<div class="sidebar-context"><p class="sidebar-label">CURRENT REPOSITORY</p>
<p id="workflow-context" class="account-note">Connect a repository to begin.</p>
<p class="sidebar-hint">Switch plans in Repositories. Your selected commit stays with you.</p></div>
<button type="button" id="sign-out">Sign out</button></aside>
<div class="workspace-main"><header class="workspace-header">
<p class="workspace-eyebrow">TESTATLAS / QUALITY WORKSPACE</p>
<h2 id="workspace-heading" tabindex="-1">Your repositories.</h2>
<p id="workspace-intro" class="workspace-intro">Start with your source.
Build checks you can trust.</p>
</header>
<section class="workspace-metrics" aria-label="Selected plan overview">
<div><span>Plans loaded</span><strong id="metric-plans">0</strong></div>
<div><span>Mapped modules</span><strong id="metric-modules">—</strong></div>
<div><span>Saved checks</span><strong id="metric-checks">—</strong></div>
<p><span class="qa-dot" aria-hidden="true"></span>
<span id="selection-status">Connect your first repository</span></p>
</section>
<section id="model-start" class="setup-guide" hidden aria-labelledby="model-start-heading">
<span class="workspace-label">Your model, your key</span>
<h3 id="model-start-heading" tabindex="-1">Bring your AI model</h3>
<p>Choose a repository first. Its model setup includes a provider, exact model ID and API key.</p>
<ol><li>Connect a public or private GitHub repository.</li>
<li>Open Model &amp; API key and analyze the pinned source.</li>
<li>Enter your key, generate proposals, then review the checks before saving.</li></ol>
<p class="account-note">Keys are used for one request and cleared when you leave source review.
Running tests requires a separate assigned Docker worker.</p>
<button type="button" id="model-connect-repository">Connect a repository</button></section>
<p id="plan-creation-status" class="account-note" hidden>Repository intake is disabled
by the workspace operator.
You can still open saved plans once storage is available.</p>
<form id="plan-form"><span class="workspace-label">Start with source</span>
<h3>Connect a repository</h3><p class="section-description">Create a saved plan from
a public or private GitHub repository.</p>
<p class="analysis-method"><strong>Rule-based intake</strong>
Maps repository paths and infers supported setup profiles. To draft AI-assisted checks,
open Review source on a saved plan and provide your model key.</p><label>Repository access
<select id="plan-access" name="repository_access"><option value="public">Public</option>
<option value="private">Private</option></select></label><label>GitHub repository URL
<input type="url" name="repository_url" required
aria-describedby="repository-url-help repository-url-error"
placeholder="https://github.com/owner/repository"></label>
<p id="repository-url-help" class="account-note">Paste only the repository URL, without
link labels or extra text. Optional .git and trailing slash are accepted.</p>
<p id="repository-url-error" role="alert" class="account-note" hidden></p>
<fieldset id="private-plan-access" hidden disabled><legend>Private repository access</legend>
<label>GitHub token for intake<input type="password" name="github_token" required
minlength="20" maxlength="512" autocomplete="off" spellcheck="false"></label>
<label><input type="checkbox" name="allow_private_source" required>
I authorize reading this private repository and saving its plan.</label>
<p class="account-note">The token is used only for this request. Refreshing private source
requires entering it again.</p></fieldset>
<button>Create plan</button></form>
<section class="plan-collection" aria-labelledby="collection-heading">
<div class="collection-heading"><div><span class="workspace-label">Repository library</span>
<h3 id="collection-heading">Saved plans</h3></div>
<button type="button" id="reload-plans">Refresh plans</button></div>
<ul id="personal-plans"></ul>
<div id="plans-empty" class="plan-empty" hidden><strong>Your first repository starts here.</strong>
Connect a repository to map its modules, review checks and prepare a test run.</div>
<button type="button" id="more-plans" hidden>Load more</button></section>
<details id="personal-storage"><summary>Evidence capacity</summary>
<p class="account-note">Storage for your account's saved evidence. Available space is a
current observation; it does not guarantee that another bundle will fit or that a worker
is ready. Limits are managed by the operator. Open a saved result to review removal
of old evidence.</p>
<button type="button" id="refresh-storage">Refresh capacity</button>
<p id="storage-status" role="status" aria-live="polite"></p>
<div id="storage-observation"></div>
<p class="account-note">Refreshing does not change limits or delete evidence. Saved
outcomes remain available after evidence expires. Backup retention is separate.</p></details>
<section id="plan-inspection" hidden aria-labelledby="inspection-heading">
<p class="dossier-label">Plan / Saved definitions</p>
<h3 id="inspection-heading" tabindex="-1">Repository map</h3>
<button type="button" id="reload-inspection">Reload plan</button>
<button type="button" id="close-inspection">Close plan inspection</button>
<p id="inspection-status" role="status" aria-live="polite"></p>
<div class="workflow-continue"><p>Ready to design checks for this source?</p>
<button type="button" id="inspection-continue">Next: connect your model →</button></div>
<div id="inspection-content"></div></section>
<section id="source-review" hidden aria-labelledby="source-heading">
<p class="dossier-label">TEST DESIGN / SOURCE TO CHECKS</p>
<h3 id="source-heading" tabindex="-1">Generate tests from source</h3>
<p class="section-description">Analyze the saved commit, connect your model,
then review its proposed checks.</p>
<ol class="generation-steps" aria-label="Test generation steps"><li>Analyze source</li>
<li>Connect model &amp; key</li><li>Generate &amp; review</li><li>Save test plan</li></ol>
<p id="source-status" role="status" aria-live="polite"></p>
<details class="source-help"><summary>How source analysis and model generation work</summary>
<p class="account-note">Analysis reads the saved commit. Analyzing again replaces its saved
proposals. Compiling creates a new plan; it does not run tests.</p>
<p>Source analysis uses parsing rules. Model generation sends the saved analysis to your
chosen provider. Neither step executes tests.</p></details>
<fieldset id="private-review-access" hidden disabled><legend>Refresh private source</legend>
<label>GitHub token for source review<input type="password" id="review-github-token" required
minlength="20" maxlength="512" autocomplete="off" spellcheck="false"></label>
<label><input type="checkbox" id="review-private-consent" required>
I authorize reading private source and saving its analysis.</label>
<p class="account-note">Saved reviews do not need a token to view or compile.
New source reads require a fresh request-only credential.</p></fieldset>
<button type="button" id="reload-source">Reload saved review</button>
<button type="button" id="close-source-review">Close review</button>
<p class="analysis-method"><strong>Source review, then optional AI</strong>
Analyze → connect your model → generate proposals → review and save.</p>
<form id="ai-proposal-form" hidden>
<h4 id="model-settings-heading" tabindex="-1">Model &amp; API key</h4>
<p id="ai-setup-note" class="account-note">Analyze pinned source to enable your model inputs.</p>
<button type="button" id="analyze-source">Analyze pinned source</button>
<fieldset id="ai-fields" disabled><legend>Connect your model</legend>
<p class="account-note">Your key is used for this request only. Your chosen provider receives
the saved analysis, including source excerpts. Private repository content can be included.
Review the proposed checks before saving.</p>
<div class="model-field"><label for="ai-provider">AI provider</label>
<select id="ai-provider" required></select></div>
<label>Exact model ID<input id="ai-model" required maxlength="200" spellcheck="false"
autocomplete="off"></label>
<div class="model-field"><label for="ai-format">API format</label><select id="ai-format">
<option value="default">Provider default</option>
<option value="chat">Chat completions</option><option value="responses">Responses</option>
</select></div>
<label>Provider API key<input type="password" id="ai-key" required maxlength="8192"
autocomplete="off" spellcheck="false"></label>
<label class="model-consent"><input type="checkbox" id="ai-consent" required>
I authorize sharing this saved analysis with the selected AI provider.</label>
<button id="generate-proposals">Generate AI proposals</button></fieldset></form>
<p id="source-summary"></p><ul id="source-files"></ul><ul id="source-warnings"></ul>
<div id="source-evidence"></div>

<h4 id="review-proposals-heading" tabindex="-1">Review generated checks</h4>
<p class="account-note">Select checks below and save a reviewed plan. Open Run &amp; evidence
to execute a supported saved plan with your assigned worker.</p>
<form id="compile-form"><div id="source-proposals"></div>
<label><input type="checkbox" id="source-reviewed" required>
I reviewed the selected expectations and their source evidence.</label>
<button id="compile-source" disabled>Save reviewed plan</button></form>
</section><section id="execution-workspace" hidden aria-labelledby="execution-heading">
<p class="dossier-label">02 / Execution ledger</p>
<h3 id="execution-heading" tabindex="-1">Run tests &amp; inspect evidence</h3>
<p class="execution-guide">Your model designs checks. Your assigned Docker worker runs them.
Check worker availability below, then queue a saved test plan and follow its recorded outcome.</p>
<p class="analysis-method"><strong>Run saved tests here</strong>Queue tests sends the selected
plan to your assigned worker. Worker status and saved history appear below. Credentials for
private execution belong in Review worker requirements, not in the AI model form.</p>
<p id="execution-status" role="status" aria-live="polite"></p>
<p id="worker-contact" class="account-note"></p>
<p class="account-note">Queueing saves a request. A dedicated worker assigned to your account
must process it. A queued or blocked job is not a passed test.</p>
<button type="button" id="queue-tests" disabled>Queue tests</button>
<button type="button" id="refresh-jobs">Refresh jobs</button>
<button type="button" id="close-execution">Close execution</button>
<section id="immediate-controls" hidden aria-label="Dedicated worker execution"></section>
<ul id="execution-jobs"></ul>
<button type="button" id="older-jobs" hidden>Load older jobs</button>
<h4>Execution history</h4><p id="execution-history-status" role="status" aria-live="polite"></p>
<button type="button" id="refresh-history">Refresh history</button>
<ul id="execution-history"></ul><button type="button" id="older-executions" hidden>
Load older attempts</button>
<section id="comparison-workspace" aria-labelledby="comparison-heading">
<form id="execution-compare-form"><h4 id="comparison-heading">Compare saved attempts</h4>
<p class="account-note">Choose two terminal attempts from this plan's loaded history.
Load older attempts to extend the choices. Changes are observations,
not proven defects or fixes.</p>
<label for="comparison-baseline">Baseline attempt</label>
<select id="comparison-baseline" required></select>
<label for="comparison-current">Current attempt</label>
<select id="comparison-current" required></select>
<button id="compare-attempts" disabled>Compare attempts</button>
<button type="button" id="clear-comparison">Clear comparison</button></form>
<p id="comparison-status" role="status" aria-live="polite"></p>
<section id="execution-comparison" aria-label="Saved execution comparison"></section></section>
<div id="execution-result"></div>
</section></div></section></section></main>
<script src="/assets/account.js" defer></script></body></html>"""
    )
