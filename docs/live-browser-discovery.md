# Isolated live browser control discovery

TestAtlas can inspect JavaScript-rendered fields in a running supported application, save bounded
browser evidence, and draft Playwright input tests from those observations. No manifest or AI key
is needed. Inspection runs inside the existing dedicated offline browser container; the API host
never launches a browser or evaluates repository scripts.

## Dashboard flow

1. Open a saved run. Under **Discover live browser inputs**, choose up to three concrete paths
   (default `/`) and create a browser discovery run. Creating the plan does not start the application.
2. On the new `discovery` run, select **Start isolated execution**. The existing worker checks out
   the pinned commit, installs/builds/starts the supported app and opens Chromium in a separate
   container. The same cancellation, timeouts, offline network and cleanup policies apply.
3. Read the inspection outcome and private `dom.json`, screenshot and trace artifacts. Inspection
   pages do **not** appear as functional test passes in module graphs. A successful inspection means
   the selected page was visited and a bounded snapshot was recorded; zero captured controls is valid.
4. Select **Draft tests from browser evidence** after a successful, cleanup-confirmed execution.
   Review the imported observations and generated fill/value or select/value flows. They remain **assumptions**.
5. Select supported cases, confirm review and compile a new `interaction` run. Execute it using a
   fresh app/browser container or download the test bundle. Observation does not prove that a later
   fill will succeed, nor does a failed fill establish an application defect.

The original source run and inspection execution remain intact. Importing observations creates a
new proposal revision on the inspection run; existing compiled runs are immutable. Optional BYOK
planning can use the bounded imported evidence without changing provider/model support or exposing
keys to application/test containers.

## Captured metadata

The inspector waits for the initial page/body and a fixed 1.5-second snapshot window. It scans at
most 100 main-page input/textarea/select controls, rejects pages above 500 controls, and records up to ten
eligible controls per page. Reports include requested path, exact run/attempt/commit/test identity,
control type, unique label or test ID, and scanned/excluded/omitted counts. Redirected paths, query
strings and fragments require separate path review and are rejected by this first profile.

Visible, enabled, editable, empty text/search/email/telephone/URL fields and textareas are eligible.
Passwords, prefilled inputs, readonly/disabled/hidden/inert fields, known sensitive labels/IDs,
ambiguous locators, unsupported constraints and inline handlers are excluded. A locator must select
exactly the observed element at capture time. Current field values, page HTML, cookies and storage state are not copied into
`dom.json`. Text fields still use fixed public synthetic samples. The versioned
`live-dom-control-v2` report can additionally capture one nonempty `option_value`
for each eligible native single-select. This comes from the observed options, not
from the current selected value or a model. It is shown for review and becomes a
`select_option` action plus matching value assertion. Imported selection evidence
uses `live-dom-select-v1` and remains bound to the private verified artifact.
Older `live-dom-input-v1` reports remain readable and cannot contain select choices.

A select must be visible/enabled, initially empty with its first option selected,
and have two to twenty direct options with explicit unique values. Choice values
are bounded to 200 characters; empty, control-character and known sensitive choices
are excluded. Multiple/size/role overrides, optgroups, nested option elements,
inline handlers, hidden options and ambiguous locators are excluded. Disabled
choices are skipped. Wrapped select labels require an explicit `aria-label` or a
unique test ID instead of inferring their option-dependent label text. Inputs and
choices share the existing scan and ten-control limits. Inspection never calls
`select_option`; only the subsequent reviewed test does.

These are bounded [selection/value assumptions](ui-select-options.md), not claims
that selection saves data or fulfils a business requirement.

The snapshot is not a hydration-completion or coverage guarantee: delayed controls, moving DOM,
iframes, closed shadow roots, hash/query routing, authenticated pages and business workflows may be
missed or unsupported. This is framework-agnostic rendered-DOM observation, not React source-code
analysis. No buttons are clicked, forms submitted, or inputs filled during discovery. Loading a page
can still cause application-side effects; use an authorized disposable test setup.

## Checkbox observations

The `live-dom-control-v3` profile introduced optional, initially unchecked
native checkboxes to the same control budget. Discovery records strict
`initial_checked: false` metadata without changing the checkbox or copying its
value. Review produces the five-step [checkbox journey](automatic-checkbox-discovery.md).
Prechecked, indeterminate, required and role-overridden controls are excluded.
Older v1/v2 reports remain readable; they cannot carry checkbox observations.

## Rendered form groups

New inspections emit `live-dom-control-v4`, retaining the earlier control metadata
and adding complete native form membership. Two or three eligible captured fields
can produce [reviewed form retention journeys](rendered-form-journeys.md). Inspection
checks ownership without editing or submitting; incomplete forms keep their
individual field drafts. Older reports remain supported.

## Evidence and privacy

The coordinator rejects reports with wrong identity/path, unexpected fields/types, inconsistent
counts, duplicate locators, excessive size or known credential-like literals. A passed inspection
requires a matching report/control count plus screenshot and trace artifacts. Imported report bytes
are rechecked against their stored digest/size before any draft is saved. Tampering or incomplete
execution fails closed; no partial drafts are saved.

Reports are limited to 64 KiB and use the existing private artifact store/download authorization.
Screenshots and traces can include application content and prefilled values even though the report
schema excludes current field values. Treat all artifacts as sensitive. Known-pattern filtering is not a complete
secret scanner. Existing single-owner authentication, production tenant/retention requirements and
independent sandbox-review gates are unchanged.

## Authenticated API

- `POST /api/v1/runs/{source_run}/browser-discovery` with `{"paths":["/","/profile"]}` returns a new
  saved inspection plan (201). Paths are relative, concrete and bounded; arbitrary target URLs,
  scripts and headers are not accepted.
- Start/read/cancel that run through the existing execution endpoints. Without a configured worker,
  it records `execution_not_configured`; no API-host fallback exists.
- `POST /api/v1/runs/{inspection_run}/browser-candidates` with `{"attempt_id":"completed-attempt-uuid"}`
  validates and imports a successful stored inspection (201). Missing attempts return 404; invalid,
  failed, uncleaned or corrupt evidence returns 409. Review/compile using the existing source routes.

Local discovery exports keep their results local. Uploading local report files into the hosted
proposal pipeline is not supported; hosted imports require a recorded verified execution.

## Private repository inspection

Private repository plans can create and start an isolated inspection with one
owner-authenticated request:

```http
POST /api/v1/runs/{source_run}/private-browser-discovery
Authorization: Basic ...
Content-Type: application/json

{
  "github_token": "YOUR_REQUEST_ONLY_GITHUB_TOKEN",
  "allow_private_source": true,
  "selection": {"paths": ["/", "/profile"]}
}
```

`selection` is optional and defaults to the root page. The same three concrete-path
limit applies. Tokens in selected paths, external URLs and unknown fields are
rejected without reflecting input. The parent must be a private application plan
with ready setup; an approved execution backend and worker policy must be configured.
Discovery plans cannot start nested discovery with this convenience operation.

A 202 response contains `plan` (the new private discovery plan) and `attempt` (the
accepted execution). Poll `/api/v1/runs/{plan.run_id}/executions/latest`, then use the
existing browser-candidates and review/compile endpoints. A 202 response confirms
acceptance, not successful checkout or inspection. The original plan is unchanged.

If the worker is busy or awaiting reconciliation, the response is 409 with
`detail.run_id` identifying a saved credential-free inspection draft. Retry that
draft through `/private-executions` with fresh GitHub access rather than creating
another inspection. Invalid input, public parents, unsupported setup and unconfigured
workers do not create a child plan. Storage errors never retain checkout access.

The request-only checkout owner is consumed before application provisioning. The
GitHub token is not passed to the app, Playwright, saved plans, evidence or queue jobs.
No application login credentials are accepted by this operation. It supports the
same bounded [private source profile](private-repository-planning.md), not authenticated
application pages, private dependency registries or remembered GitHub connections.

Only successful, cleanup-confirmed inspection evidence may produce drafts. Review
remains mandatory; compiled tests retain the private marker and require fresh access
through `/private-executions`. Browser observation remains separate from functional
verification. This API flow has no new dashboard credential-entry form.

Private checkout blockers now distinguish authorization/unavailable commit responses,
GitHub rate limits, checkout deadlines, integrity failures and unsupported source.
Execution explanations reference those recorded codes and suggest checks without
claiming an application defect. A 404 cannot distinguish a missing repo/commit from
insufficient token permissions. Tokens and upstream response bodies are never included.

Validation combines authenticated API tests with mocked GitHub/runner evidence and a
real offline Docker/Chromium fixture that inspects hydrated controls, imports drafts,
and executes the reviewed tests using a new authenticated mock checkout. No live
private GitHub credential is used.
