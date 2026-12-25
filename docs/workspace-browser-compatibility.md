# Workspace browser compatibility

CI exercises the trusted TestAtlas workspace in Playwright's pinned Chromium,
Firefox and WebKit builds on Linux. The selected engine must launch; there is no
fallback to Chromium. These are browser-engine checks, not certification of Safari,
mobile devices, operating-system browser packages or assistive technologies.

| Scope | Chromium | Firefox | WebKit |
| --- | --- | --- | --- |
| Repository intake, filters, navigation and source/BYOK review | Workspace checks | Workspace checks | Workspace checks |
| Private-access consent, request-only keys, errors and cancellation controls | Workspace checks | Workspace checks | Workspace checks |
| Evidence consent, issuance, history, revocation and scoped guest downloads | Workspace checks | Workspace checks | Workspace checks |
| Historical results, retention labels and offline HTML report downloads | Workspace checks | Workspace checks | Workspace checks |
| Narrow viewport layout, keyboard focus and idle-polling protection | Workspace checks | Workspace checks | Workspace checks |
| Generated application tests and controlled known-defect benchmark | Existing runner checks | Outside this scope | Outside this scope |
| Dedicated offline application-container runner | Existing Chromium runner | Outside this scope | Outside this scope |

The eleven workspace scenarios use the real FastAPI HTTP endpoints, bounded
synthetic repository/source responses, a test model and controlled execution
services. They do not call real providers or execute arbitrary repository code.
The Chromium job additionally runs the existing generated-runner and known-defect
checks. Application-container security and runner support are unchanged.

## Run a specific engine

Install the pinned test tooling and the desired engine on a supported local host:

```bash
uv sync --locked --extra dev
uv pip install 'playwright==1.64.1'
uv run --no-sync playwright install --with-deps firefox
TESTATLAS_DASHBOARD_BROWSER=1 uv run --no-sync pytest \
  tests/integration/test_source_dashboard.py \
  tests/integration/test_workspace_browser.py \
  tests/integration/test_evidence_dashboard_browser.py \
  tests/integration/test_private_workspace_browser.py \
  --testatlas-dashboard-browser=firefox --junitxml=workspace-firefox.xml -q
```

Use `chromium` or `webkit` in both the installation and selection to run the other
engines. The default remains Chromium for existing commands. The explicit option
only selects the workspace browser; it does not change application-runner tests.
The opt-in environment switch is still required. A missing Playwright installation
can skip opt-in checks locally; CI installs the exact tooling and treats a missing
browser executable as a failure. Do not treat an all-skipped local run as acceptance.

CI archives per-engine JUnit XML for fourteen days, with actual launched browser
names/versions and per-scenario results. The Chromium artifact includes its additional
runner tests. Use artifacts from the same workflow/commit; GitHub run metadata binds
them to the source revision. No real credentials, customer repositories or private
page captures are used. Browser tooling is a CI/development dependency, not added to
the TestAtlas runtime wheel.

Full screen-reader accessibility, real-device behavior, native Safari and deployment-
specific configuration/security acceptance remain separate release gates.


Report links use authenticated same-origin fetch with a 2 MiB streaming ceiling and
15-second request timeout, then request a Blob download using the exact attempt-scoped
filename. Errors show a fixed retry message without rendering response HTML. This
avoids relying on native HTML attachment navigation in WebKit. The response attachment
headers and restrictive offline CSP remain unchanged. Without JavaScript the native
attachment link remains available; browser behavior for that fallback can differ.
