# Workspace keyboard interaction

The shared workspace provides native keyboard navigation for its implemented screens.
Tab first reaches **Skip to content**; Enter focuses the main content target, and the
next Tab continues through controls inside that content. The skip control stays within
the viewport at the supported 320px minimum width.

## Wide tables

Saved plans, repository modules, module-result graphs, active requests and execution
comparison tables have named, focusable scroll regions. Each table retains a caption;
comparison tables identify the selected results and observed changes separately.
Tab can reach a region, and native horizontal arrow scrolling can reveal wide columns.
Links, inputs and expandable details inside tables retain their normal behavior.
The focus ring is drawn inside the scroll region so overflow does not clip it.

These regions do not introduce custom arrow-key handlers, external libraries or traps.
Module graphs keep their textual counts, status names and existing image descriptions.

## Older execution history

When **Load older executions** was focused to request a page, successful loading moves
focus to the first new attempt link. An empty page focuses the end-of-history message
when the paging control disappears. Failures re-enable and focus the same paging
control so a keyboard user can retry.

If the user has already moved focus elsewhere, the response leaves that focus alone.
Responses are checked for bounded item count, valid attempt IDs, matching run scope,
known execution statuses, duplicate IDs and a consistent cursor. All new rows are built
before insertion; malformed data cannot partly append a page or advance its cursor.
Errors display a fixed retry message rather than response bodies or parser details.

## Comparison baseline selection

Saved baseline selectors reference a polite, atomic status region describing loading,
available choices, empty pages and failures. Options remain disabled until a complete
valid list is available. Exact-ID fields stay enabled as a fallback. Clearing the saved
run also clears its old IDs; manual edits invalidate pending list responses without
changing focus or replacing the entered IDs. The normal exact-ID form remains usable
with scripts disabled. See [execution comparisons](execution-comparisons.md).

## Live observations and refresh

Idle polling pauses while a request is busy, a key/password is entered, or an interactive
element/keyboard region is focused. This includes links, buttons, summaries and explicit
focus targets as well as fields. The user can refresh deliberately; run pages now include
**Refresh status** with a description that reloading clears request-only inputs.
No key, token or focus state is stored in browser storage.

## Verification scope

API checks cover shared main targets, named regions, captions, authentication and cache
headers. Chromium checks cover the skip target and next Tab, 320px skip-link fit,
390px graph scrolling, history success/error/empty/malformed responses, preserving focus
when it moved elsewhere, and paused polling during keyboard interaction. Installed-wheel
acceptance checks that the packaged skip target is present.

These are targeted keyboard improvements, not a completed screen-reader, cross-browser
or full accessibility certification. Broader frontend acceptance remains a release gate.
