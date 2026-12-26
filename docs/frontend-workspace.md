# TestAtlas frontend workspace

The existing FastAPI application serves the frontend; no separate Node install or frontend server is
required. Open `/` or `/dashboard/runs` after starting the application. Authentication remains the
existing single-owner HTTP Basic login: username `testatlas`, password from your private
`TESTATLAS_RUN_ACCESS_TOKEN`. Use HTTPS if accessing it beyond local development.

## Available screens

| Screen | Features connected to the existing backend |
| --- | --- |
| Runs & repositories | Public/private GitHub URL intake with request-only access, inline request errors, saved-run links, search/status filters, empty state and bounded summary counts |
| Run overview | Pinned commit, setup status/blockers, scripts/runtime/evidence, source provenance and scope limitations |
| Modules | Full discovered inventory including uncovered components/services, type/search filters, separate UI/API status graphs and expandable saved definitions |
| Test planning | Source analysis, evidence review, deterministic proposals, request-only BYOK provider/model settings and reviewed compilation |
| Setup and execution | Preflight checks/cancellation, immediate execution, explicit test credential consent, durable queue requests/cancellation and live phase observations |
| Results & evidence | Structured UI/API observations, expectation basis, authenticated screenshots/traces/downloads and evidence-bound failure explanations |
| History | Saved execution snapshots, older-history loading, previous-execution comparison and baseline selectors with exact-ID fallback |
| Queue & workers | Contact/slot/cleanup diagnostics, active queue requests and cancellation, read-only recovery audit |
| Getting started | Supported application/test/provider scope, run choices and dedicated-worker/recovery guidance |

All saved-data pages and JavaScript assets retain the same authentication and no-store policy.
Screenshots load only through same-origin authenticated artifact endpoints; existing integrity and
run/attempt scope checks still apply. No external font, UI library, analytics or asset service is loaded.

## First run

1. Install locked dependencies with `uv sync --locked --extra dev`.
2. Set `TESTATLAS_RUN_ACCESS_TOKEN` to a private random value of at least 32 characters.
3. Start `uv run uvicorn testatlas.main:app --host 127.0.0.1 --port 8000`.
4. Open `http://127.0.0.1:8000/`, authenticate, and paste a public GitHub repository URL.
5. Choose **Analyze repository**. A saved plan opens automatically; no application is started.
6. Inspect modules and setup blockers, then use **Test planning** to analyze source and review checks.
7. Create a reviewed executable run, or inspect/download the saved smoke definitions.
8. Use execution controls only with a configured isolated backend or dedicated queue worker.

The default API has no execution backend. The UI states this explicitly; starting immediate execution
records a blocker. Queuing saves work for a separately running dedicated worker. A ready inferred
profile is not runtime success. See [execution workers](execution-worker.md) and
[durable queue setup](execution-queue.md) before enabling execution.

## Evidence capacity

The **Evidence storage** screen shows usage and exact policy values, with owner-confirmed
limit updates through the existing revision-checked API. Presets fill values without
saving. Concurrent changes require refresh; lowering the limit never deletes evidence.
The storage link in diagnostics opens this screen. See [evidence storage](evidence-storage.md).

## Workspace diagnostics

The **Queue & workers** screen includes configuration, recent consumer contact,
cleanup/slot state and evidence capacity with recovery guidance. Its authenticated
JSON endpoint is `/api/v1/runs/workspace/status`. Configured/reported components
remain unverified; this view cannot guarantee admission or start/repair work.
See [workspace diagnostics](workspace-diagnostics.md).

## Evidence sharing

Each evidence file in the run results offers **Manage short-lived evidence links**.
The same controls and original file metadata are available on exact historical
execution snapshots. HTML comparisons label expired current/baseline evidence
independently and keep recorded results unchanged.
Create a short-lived link only after explicit sharing consent; copy it with a separate
button. The displayed capability clears when hidden, closed, expired or navigating away.
Link history contains metadata only, with pagination and individual revocation. It remains
available after retention and when signing is disabled. Ordinary owner downloads still
use the authenticated artifact endpoint. See [evidence links](evidence-links.md).

## Interaction and data rules

- Summary counts use saved plans and latest actual outcomes, with their scope stated. They never
  fabricate a sample pass rate. Saved runs have bounded 50-plan pages with **Older saved runs**
  and **Back to latest runs** navigation. Counts and filters apply only to the displayed page.
  See [saved-run pagination](saved-run-pagination.md).
- Discovery inspections are labelled separately from functional test execution. Uncovered modules
  remain in the inventory even when no tests target them.
- Baseline selectors show supported saved plans for the same repository and the latest 20 executions
  of a chosen plan. Exact IDs remain available for older or explicitly chosen comparisons.
  Clearing a saved selection clears its IDs; typing exact IDs keeps late picker responses
  from replacing the manual selection. Loading, empty and failure states are announced.
- History can load older execution pages from the existing bounded history endpoint.
- Queue diagnostics and recovery audit are observations. Browser controls cannot apply recovery;
  the existing offline operator process and stopped-worker review are still required.
- GitHub tokens, model keys and test credentials are neither persisted in browser storage nor rendered back from saved
  settings. Existing provider/source-sharing and test-credential consent remain mandatory. Keys are
  cleared before requests are sent; credentialed runs omit raw captures as before.
- Polling defers refresh while an interactive control or keyboard region is focused,
  a password/key is entered, or a request is in flight.
  Refresh occurs only while idle on active run/queue views or the worker-status page.
- Keyboard focus, skip navigation, semantic labels, textual status badges, collapsible definitions and
  responsive navigation support desktop and mobile use. Wide module/result tables scroll within their
  own containers rather than expanding the page.
  [Keyboard interaction](workspace-keyboard.md) covers named scroll regions, skip-target focus,
  history-page focus handoff and explicit status refresh without losing the user's place.

For private intake, select **Private**, supply a repository-scoped read-only GitHub token and
explicitly authorize access. On the saved private run, supply a fresh token and consent before source
analysis, setup checks, browser inspection or immediate execution. The fields clear before the
request; failed requests need a fresh token too. Visibility changes and page transitions clear the
GitHub fields. Cancellation, reviewed compilation, evidence and stored results need only owner login.
Application execution credentials stay in a separate nested request field; BYOK retains its own key
and source-sharing consent. Private browser inspection starts immediately. A busy worker leaves a
credential-free inspection draft with a recovery link to retry later. Private runs cannot be queued.

Remembered GitHub connections, deployed-URL intake, user/organization accounts and saved-key vaults
remain unsupported.

## Validation

API tests verify authenticated screens/assets, intake and immutable saved plans, error/CSP behavior,
recovery audit escaping, active queue views and scoped screenshot delivery. Browser CI exercises empty
intake, request errors, repository creation, module/run filters, setup blockers, queue cancellation,
credential preservation during polling, history pagination and 390px layouts. Existing browser checks
continue to cover source consent/BYOK, compilation, credentialed execution, browser discovery and saved
baseline comparisons. Dedicated Docker checks continue to validate the isolated execution pipeline.

Private dashboard browser checks exercise consent, visibility switching, clearing/restoration,
real private intake/source analysis/compilation, setup and execution blockers, separate application
credentials, safe error rendering, combined inspection request/redirect and busy-draft recovery,
credential-free cancellation and 390px layouts. Worker-response interception tests UI routing;
the dedicated private Docker fixtures verify actual isolated checkout, inspection and execution.


## Browser compatibility checks

The [workspace compatibility suite](workspace-browser-compatibility.md) exercises
repository/private/BYOK workflows, keyboard and narrow-view interactions, evidence
controls and offline reports in Chromium, Firefox and WebKit on Linux. CI archives
engine/version and scenario results. This does not extend the application-container
runner beyond Chromium or replace real-device, Safari or screen-reader acceptance.
