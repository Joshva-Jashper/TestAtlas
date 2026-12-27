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
.auth-shell input{width:100%;box-sizing:border-box}.auth-shell label{display:block;margin:14px 0}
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
<p class="account-note">This first account workspace supports public repository plans and
bundle downloads. Execution and source review are available through the operator workspace.</p>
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
<form id="plan-form"><label>Public GitHub repository URL
<input type="url" name="repository_url" required placeholder="https://github.com/owner/repository"></label>
<button>Create plan</button></form>
<button type="button" id="reload-plans">Refresh plans</button>
<ul id="personal-plans"></ul><button type="button" id="more-plans" hidden>Load more</button>
</section></section></main><script src="/assets/account.js" defer></script></body></html>"""
    )
