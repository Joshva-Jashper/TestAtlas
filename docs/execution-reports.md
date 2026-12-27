# Offline execution reports

Open a saved run's **Results & evidence**, or an exact historical execution, and
choose **Download execution report**. Owner authentication is required at
`GET /api/v1/runs/{run_id}/executions/{attempt_id}/report`. The HTML attachment opens
without a server or internet connection and can be printed from the browser.

The report contains the exact selected run/attempt/commit, status/reason,
container cleanup and safety hold, restricted-evidence flag, snapshot digest,
recorded outcome counts, per-check observations and original artifact metadata/hashes.
Missing outcomes remain **not recorded**; blocked, cancelled, timed-out or running
attempts do not become successful test results. Failure observations are not proven
root causes. Assumption-based expectations still require requirement review.

The export reads one read-only PostgreSQL transaction. It does not initialize or repair
storage, read capture BLOBs, issue grants, call providers, execute tests or change
retention. Raw captures, full test definitions, literal request/action inputs,
credential fields and temporary evidence links are excluded. Private repository
names, check titles and artifact paths remain metadata: review before sharing.
This is not an automatically redacted public report.

Artifact hashes describe originally stored files; exporting does not verify the
current bytes. Purge tombstones are reflected even after capture deletion. **No
purge recorded** is not an availability or integrity guarantee; retention may
change after download. Restricted or purged captures are never reconstructed.
Running reports are changing snapshots. The saved digest identifies the selected
plan/attempt, not a signature or a guarantee about later artifact availability.

Dynamic metadata is HTML-escaped. The standalone file uses no JavaScript or external
assets, includes an offline Content-Security-Policy meta tag and uses print-friendly
styles. The endpoint adds attachment, no-store, nosniff, no-referrer and restrictive
CSP headers. There is no public report endpoint or PDF server dependency.

API tests cover authentication, exact historical selection, unsafe metadata,
omitted inputs/grants, read-only access, incomplete states, purge and storage failures.
The dashboard Chromium check downloads and opens the file offline. Installed-wheel
and packaged real-container acceptance exercise blocked, healthy and known-defect
exports from the shipped package. These checks do not close the independent
production sandbox/security or full accessibility acceptance gates.


Workspace downloads use a bounded same-origin fetch (2 MiB, 15 seconds) and a temporary
Blob URL, which is revoked after download initiation. Responses and errors are not
rendered into the workspace. Failures show a fixed retry message and re-enable the
link. The owner-only attachment endpoint and offline meta CSP are unchanged. Direct
HTTP clients can still download the attachment; native link fallback without JavaScript
may behave differently across browsers.
