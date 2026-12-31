# Inspect a saved personal plan

Choose **Inspect plan** on an owned saved-plan card. The view reads the exact saved
plan through the existing bearer-protected `GET /api/v2/runs/{run_id}` route. It shows
the repository, plan UUID, pinned commit, suite kind, public/private marker, setup
inference and discovered module inventory. Opening or reloading the view does not
fetch GitHub source, call a model, initialize evidence storage or execute tests.
Previously saved private metadata does not require entering another GitHub token.

## Definitions and planning gaps

The three counts describe discovered modules, saved checks and modules without a
saved check. They describe definitions, not execution coverage, pass rates or verified
behavior. A module with no saved check is a planning gap, not a failure. Open
**Execution** for recorded outcomes, history and evidence. Discovery suites explicitly
state that their visits collect observations rather than verify functional behavior.

Module rows show their saved check count and a bar split between the saved `not_run`
and `blocked` plan statuses. Bar widths use the largest module count in the complete
plan as their scale, including when filters change. Exact counts remain available as
text and accessible labels. No passed/failed/attempt results are inferred or mixed
into this view; a historical execution does not rewrite the saved plan's status.

Search matches module names, source paths and inferred route paths. Group filters
separate UI pages/components, API endpoints, and services/existing test files. The
view renders 25 matching modules at a time. Changing search/group starts at the first
page and preserves focus in the active filter. Pagination focuses the matching-module
heading. The counts above remain whole-plan counts, while the paging message describes
only matching modules. Empty inventories and no-match filters have distinct messages.

Expand a module to inspect its discovery evidence/confidence and saved check titles,
paths, expectation bases, expectations and source provenance. **Full saved definition**
shows the complete recorded check as text, including reviewed flows, response contracts,
request parameters and credential reference names where present. Repository-controlled
text is never treated as markup or executable code. The renderer does not infer a
business requirement from a path or relabel assumptions as documented behavior.

Source links are offered only for HTTPS GitHub blob/commit URLs matching this exact
repository and commit, without credentials, query or fragment. They open separately
with no opener/referrer. Invalid or unpinned links are omitted while the saved source
path/evidence remains visible. This does not check that a private GitHub account can
currently open a link; that access remains GitHub's responsibility.

## Setup and recovery

Expand **Setup inference** to review saved runtime/profile/package-manager fields,
commands, blockers, dependencies and their evidence. Uninferred fields are labelled
explicitly. Commands are declarations displayed as text. A ready inference or absence
of recorded blockers does not establish dependency cache availability, worker readiness
or execution admission. **Discovery limits and plan assumptions** retains the saved
limitations and inventory warnings.

The view loads a fresh saved-plan response on each open/reload. It refuses inconsistent
IDs, duplicate modules/tests, unsupported plan-status values and checks that reference
unknown modules instead of publishing partial or misleading counts. Rendering is
bounded to 10,000 modules and 200 checks (the generated smoke-suite ceiling); rows and
check detail DOM are bounded/lazy. An invalid/unavailable response clears old content
and leaves **Reload plan** available. No new API, schema, quota or worker configuration
is introduced.

**Close plan inspection** clears the loaded metadata and restores focus to its plan
card when still present. Sign-out also clears the view. Request sequence/account
checks prevent delayed responses from reopening closed content, replacing a newer
selection or restoring another account's screen. The existing API remains responsible
for verified bearer identity and owner isolation; the browser is not an authorization
boundary. Saved definitions may contain private names, paths and example inputs.

Controlled three-engine acceptance uses real disposable PostgreSQL and mocked Auth
and GitHub. It covers counts, pagination, filtering/focus, full definitions, zero-check
modules, empty/blocked plans, private metadata, text escaping, pinned-link suppression,
invalid responses and reload, late responses after close/sign-out/selection change,
no source fetch/storage mutation and 320px overflow. Desktop/mobile captures are
archived with CI. Hosted deployment and wider release/security acceptance remain
separate.
