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
.auth-shell{max-width:1040px;margin:48px auto;padding:20px;display:grid;
grid-template-columns:minmax(0,1fr) minmax(0,1.25fr);gap:32px}
.auth-shell fieldset{min-width:0;margin:12px 0;border:1px solid var(--line)}
.auth-shell input,.auth-shell select{width:100%;box-sizing:border-box}
.auth-shell input[type=checkbox]{width:auto}
.auth-shell pre{white-space:pre-wrap;overflow-wrap:anywhere;max-height:240px;overflow:auto}
.source-case,#source-evidence,#execution-result{overflow-wrap:anywhere}
.source-case{border-top:1px solid var(--line);padding:10px 0}
.auth-shell label{display:block;margin:14px 0}
.auth-shell [hidden]{display:none!important}.auth-shell ul{padding-left:20px;overflow-wrap:anywhere}
.auth-shell .account-intro{padding:24px}.account-intro h1{font-size:2.5rem;line-height:1.15}
.account-note{color:var(--muted);font-size:.9rem}.auth-shell button{margin:8px 8px 8px 0}
@media(max-width:680px){.auth-shell{grid-template-columns:minmax(0,1fr);margin:12px auto;gap:12px}}
</style></head><body data-account-mode="""
        + '"'
        + mode
        + '"'
        + """>
<a href="#account-content">Skip to account</a><main class="auth-shell" id="account-content">
<section class="account-intro"><p>TESTATLAS</p><h1>Your tests.<br>Your workspace.</h1>
<p>Plan checks for your repository and keep your saved work in your own account.</p>
<p class="account-note">Review repository source, select supported checks
and download reviewed plans.
Execution remains available through the operator workspace.</p>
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
