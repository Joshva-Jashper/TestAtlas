"""Accessible account entry and a bearer-authenticated personal saved-plan workspace."""

from testatlas.web.workspace import CSS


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
</style></head><body data-account-mode="""
        + '"'
        + mode
        + '"'
        + """>
<a href="#account-content">Skip to account</a><main class="auth-shell" id="account-content">
<section class="account-intro"><p class="account-wordmark">TestAtlas</p>
<h1>From repository<br>to recorded results</h1>
<p>Review source, choose test expectations and inspect execution evidence in your own workspace.</p>
<p class="account-note account-principle">Evidence before conclusions.<br>
A saved plan is not a passed test. Review the source, then inspect the recorded outcome.</p>
</section><section class="panel"><p id="account-status" role="status" aria-live="polite">
Loading account…</p><noscript>JavaScript is required to sign in.</noscript>
<div id="account-forms">
<form id="login-form" method="post"><h2>Sign in</h2>
<label>Email<input type="email" name="email" required maxlength="254"
autocomplete="username"></label>
<label>Password<input type="password" name="password" required maxlength="256"
autocomplete="current-password"></label>
<button disabled>Sign in</button><p>New here? <a href="/register">Create an account</a></p></form>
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
<p class="account-note">Your session stays in this tab. Reloading requires signing in again.</p>
</div><section id="personal-workspace" hidden><h2>Your saved plans</h2>
<button type="button" id="sign-out">Sign out</button>
<form id="plan-form"><label>Repository access
<select id="plan-access" name="repository_access"><option value="public">Public</option>
<option value="private">Private</option></select></label><label>GitHub repository URL
<input type="url" name="repository_url" required placeholder="https://github.com/owner/repository"></label>
<fieldset id="private-plan-access" hidden disabled><legend>Private repository access</legend>
<label>GitHub token for intake<input type="password" name="github_token" required
minlength="20" maxlength="512" autocomplete="off" spellcheck="false"></label>
<label><input type="checkbox" name="allow_private_source" required>
I authorize reading this private repository and saving its plan.</label>
<p class="account-note">The token is used only for this request. Refreshing private source
requires entering it again.</p></fieldset>
<button>Create plan</button></form>
<button type="button" id="reload-plans">Refresh plans</button>
<ul id="personal-plans"></ul><button type="button" id="more-plans" hidden>Load more</button>
<section id="source-review" hidden aria-labelledby="source-heading">
<h3 id="source-heading" tabindex="-1">Review pinned source</h3>
<p id="source-status" role="status" aria-live="polite"></p>
<p class="account-note">Analysis reads the saved commit. Analyzing again replaces its saved
proposals. Compiling creates a new plan; it does not run tests.</p>
<fieldset id="private-review-access" hidden disabled><legend>Refresh private source</legend>
<label>GitHub token for source review<input type="password" id="review-github-token" required
minlength="20" maxlength="512" autocomplete="off" spellcheck="false"></label>
<label><input type="checkbox" id="review-private-consent" required>
I authorize reading private source and saving its analysis.</label>
<p class="account-note">Saved reviews do not need a token to view or compile.
New source reads require a fresh request-only credential.</p></fieldset>
<button type="button" id="reload-source">Reload saved review</button>
<button type="button" id="analyze-source">Analyze pinned source</button>
<button type="button" id="close-source-review">Close review</button>
<p id="source-summary"></p><ul id="source-files"></ul><ul id="source-warnings"></ul>
<div id="source-evidence"></div>
<form id="ai-proposal-form" hidden><fieldset id="ai-fields" disabled>
<legend>Draft proposals with your model</legend>
<p class="account-note">Send this saved analysis, including its source excerpts, to your chosen
provider. This can include private repository content. Your API key is used only for this
request. Model proposals still need your review; no tests run here.</p>
<label for="ai-provider">AI provider</label><select id="ai-provider" required></select>
<label>Exact model ID<input id="ai-model" required maxlength="200" spellcheck="false"
autocomplete="off"></label>
<label for="ai-format">API format</label><select id="ai-format">
<option value="default">Provider default</option>
<option value="chat">Chat completions</option><option value="responses">Responses</option>
</select>
<label>Provider API key<input type="password" id="ai-key" required maxlength="8192"
autocomplete="off" spellcheck="false"></label>
<label><input type="checkbox" id="ai-consent" required>
I authorize sharing this saved analysis with the selected AI provider.</label>
<button id="generate-proposals">Generate AI proposals</button></fieldset></form>
<form id="compile-form"><div id="source-proposals"></div>
<label><input type="checkbox" id="source-reviewed" required>
I reviewed the selected expectations and their source evidence.</label>
<button id="compile-source" disabled>Save reviewed plan</button></form>
</section><section id="execution-workspace" hidden aria-labelledby="execution-heading">
<h3 id="execution-heading" tabindex="-1">Execution jobs</h3>
<p id="execution-status" role="status" aria-live="polite"></p>
<p id="worker-contact" class="account-note"></p>
<p class="account-note">Queueing saves a request. A dedicated worker assigned to your account
must process it. A queued or blocked job is not a passed test.</p>
<button type="button" id="queue-tests" disabled>Queue tests</button>
<button type="button" id="refresh-jobs">Refresh jobs</button>
<button type="button" id="close-execution">Close execution</button>
<ul id="execution-jobs"></ul>
<h4>Execution history</h4><p id="execution-history-status" role="status" aria-live="polite"></p>
<button type="button" id="refresh-history">Refresh history</button>
<ul id="execution-history"></ul><button type="button" id="older-executions" hidden>
Load older attempts</button><div id="execution-result"></div>
</section></section></section></main>
<script src="/assets/account.js" defer></script></body></html>"""
    )
