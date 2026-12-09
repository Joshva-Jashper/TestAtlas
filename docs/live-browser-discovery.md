# Isolated live browser input discovery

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
   Review the imported observations and generated fill/value flows. They remain **assumptions**.
5. Select supported cases, confirm review and compile a new `interaction` run. Execute it using a
   fresh app/browser container or download the test bundle. Observation does not prove that a later
   fill will succeed, nor does a failed fill establish an application defect.

The original source run and inspection execution remain intact. Importing observations creates a
new proposal revision on the inspection run; existing compiled runs are immutable. Optional BYOK
planning can use the bounded imported evidence without changing provider/model support or exposing
keys to application/test containers.

## Captured metadata

The inspector waits for the initial page/body and a fixed 1.5-second snapshot window. It scans at
most 100 main-page input/textarea controls, rejects pages above 500 controls, and records up to ten
eligible controls per page. Reports include requested path, exact run/attempt/commit/test identity,
control type, unique label or test ID, and scanned/excluded/omitted counts. Redirected paths, query
strings and fragments require separate path review and are rejected by this first profile.

Visible, enabled, editable, empty text/search/email/telephone/URL fields and textareas are eligible.
Passwords, prefilled inputs, readonly/disabled/hidden/inert fields, known sensitive labels/IDs,
ambiguous locators, unsupported constraints and inline handlers are excluded. A locator must select
exactly the observed element at capture time. No values, page HTML, cookies or storage state are
copied into `dom.json`. Values for generated tests are the same fixed public synthetic data as
[static discovery](automatic-ui-discovery.md).

The snapshot is not a hydration-completion or coverage guarantee: delayed controls, moving DOM,
iframes, closed shadow roots, hash/query routing, authenticated pages and business workflows may be
missed or unsupported. This is framework-agnostic rendered-DOM observation, not React source-code
analysis. No buttons are clicked, forms submitted, or inputs filled during discovery. Loading a page
can still cause application-side effects; use an authorized disposable test setup.

## Evidence and privacy

The coordinator rejects reports with wrong identity/path, unexpected fields/types, inconsistent
counts, duplicate locators, excessive size or known credential-like literals. A passed inspection
requires a matching report/control count plus screenshot and trace artifacts. Imported report bytes
are rechecked against their stored digest/size before any draft is saved. Tampering or incomplete
execution fails closed; no partial drafts are saved.

Reports are limited to 64 KiB and use the existing private artifact store/download authorization.
Screenshots and traces can include application content and prefilled values even though the report
schema excludes values. Treat all artifacts as sensitive. Known-pattern filtering is not a complete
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
