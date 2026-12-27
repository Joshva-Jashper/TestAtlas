# Supported-profile release: 31 December 2026

The original date and work order below are historical planning targets. The first
release scope has since expanded to require Supabase PostgreSQL, registration/login,
Google/GitHub sign-in and isolated user workspaces. These are pre-release gates,
not post-release follow-ups; the original supported-profile checks remain necessary
but are no longer sufficient. See [migration work](supabase-migration.md) and the
[opt-in tenant read boundary](tenant-read-api.md).

- [ ] Complete owner-scoped storage and verified legacy-data migration/rollback.
- [ ] Complete registration, verification, login, reset, logout and OAuth flows.
- [ ] Verify cross-user isolation across APIs, jobs, evidence and recovery.
- [ ] Validate hosted Supabase integration and disable/separate legacy owner access.

Target a usable end-to-end release for the supported repository profiles. Freeze
new release features after 28 December; use 29–31 December for packaging, acceptance
checks and fixes. This is a delivery checklist, not an assertion that every
repository or business workflow is supported.

## Frozen scope

- GitHub repository intake and pinned analysis, with public access and request-only
  private operations already supported by the backend.
- Vite and declared Express/npm setup, including the bounded optional Redis profile.
  Unsupported setups and uncached dependencies show explicit blockers.
- UI/API module views, source/browser evidence and reviewed bounded Playwright tests.
- Request-scoped BYOK, isolated dedicated-worker execution, private evidence,
  failure stages/explanations and execution history/comparisons.
- A frontend that makes those implemented workflows usable, plus reproducible
  setup/run/export instructions and a controlled demo.

## Acceptance gates still to close

The [fresh API environment record](acceptance/local-api-8d15a9a.md) documents a real
runtime-only installation/probe on the existing workspace. It narrows the API handoff
gap but does not close clean-host worker or deployment acceptance.

Use the ordered [clean-host acceptance runbook](clean-host-acceptance.md) to gather
host-specific evidence. The runbook itself does not close any gate below.

- [ ] Verify a fresh installation and the documented worker/cache/security-profile
  setup on a clean supported host.
- [ ] Review the whole repository-to-results workflow for unsupported prerequisites,
  empty discovery, cancelled/failed runs, evidence access and clear recovery actions.
- [ ] Complete frontend layout, navigation and accessibility checks for implemented
  features, including new private/discovery capabilities where exposed.
- [ ] Verify the release candidate against controlled UI/API examples and archive
  exact commit, configuration and execution evidence.
- [ ] Validate deployment configuration, private storage/backups, health diagnostics
  and an operator rollback/recovery guide for the intended demo environment.
- [ ] Resolve release-blocking defects; publish supported/unsupported capabilities,
  known limitations and reproducible local/export instructions.
- [ ] Prepare release notes and a reviewed release candidate before tagging.

Hosted execution remains disabled by default. An independent sandbox/security
review is still a gate for exposing arbitrary untrusted workloads; passing the
controlled fixtures does not satisfy that production review.

## Comparison selection review

The comparison picker now clears stale IDs when deselected, preserves manual edits
across late responses and publishes only complete, validated choice lists. Shared
three-engine checks include empty/error states, malformed scope/IDs/cursors, focus
preservation and the script-disabled exact-ID form. These targeted fixes narrow the
frontend workflow gap; the full layout, real-device and accessibility gates remain
open. See [baseline selection](execution-comparisons.md#baseline-selection-in-the-workspace).

## Workspace keyboard improvements

[Keyboard interaction](workspace-keyboard.md) adds a focusable skip target and named
table regions, preserves the user's focus during history loading and idle polling,
and provides explicit status refresh. API, Chromium and package checks cover these
specific interactions. Full frontend/screen-reader/cross-browser acceptance above
remains open.

## Executed-evidence recovery acceptance

The [controlled recovery drill](database-backup.md#controlled-executed-evidence-acceptance)
uses the installed backup CLI after real packaged UI/API execution. It checks restored
outcomes/evidence and explanation identity, preserves pending work without replay,
requires operator review and verifies external evidence-link key rotation. Raw database
copies and capability tokens are not CI artifacts. Deployment-specific activation,
external resource reconciliation and independent security gates remain open.

## Earlier saved-run browsing

[Saved-run pagination](saved-run-pagination.md) removes the dashboard's latest-50-only
browsing limit while preserving bounded reads, page-scoped filters/counts and exact
private run links. Stable cursors and read-only history reads cover that workflow gap;
broader release, deployment and security acceptance remains separate.

## Packaged execution acceptance

[Packaged container acceptance](packaged-container-acceptance.md) combines a fresh
runtime-only wheel with HTTP intake/analysis/review/queueing, real offline UI/API
execution, authenticated evidence and persisted dashboard results after restart.
It archives exact controlled-fixture provenance and a deliberately failing contract
alongside a healthy suite. This narrows the package-to-execution acceptance gap;
the broader clean-host and independent security/deployment gates remain open.

## Worker configuration inspection

The dedicated [worker inspector](worker-doctor.md) checks policy schemas, security
profile hashes, reported daemon isolation controls and both preloaded image manifests
without creating workloads or opening a run store. Shared backend checks enforce the
same metadata gates during execution. Runtime/security enforcement and a complete
clean-host installation still require the independent acceptance gates above.

## Historical evidence controls

Historical execution snapshots expose the same attempt-scoped evidence controls as
the latest run, including metadata and link revocation after retention. HTML comparisons
label expiry separately on each side without changing recorded outcomes. This closes
that workflow gap; the broader end-to-end and deployment acceptance gates remain open.

## Evidence-capacity controls

The owner [storage screen](evidence-storage.md#owner-dashboard-controls) exposes usage
and explicit revision-checked quota updates. It does not purge artifacts or repair
storage; a stale policy requires a refresh. Supabase PostgreSQL is the persistence layer;
Supabase migration is deferred until the release is complete.

## Workspace observations

[Workspace diagnostics](workspace-diagnostics.md) exposes authenticated configuration,
queue/cleanup and evidence-capacity observations in the worker dashboard and API.
It does not probe runtimes, repair stores, start work or guarantee admission. Clean-host
worker setup and deployment acceptance remain the separate gates above.

## Known-defect calibration

[Known-defect acceptance](known-defect-benchmark.md) compares one unchanged generated
UI/API suite with a healthy reference, eight modeled faults and a deliberately
unasserted business-rule fault. It archives structured detections, misses, false
failures and real browser evidence. This bounded fixture does not close broader
known-defect efficacy, business-workflow or clean-host security acceptance gates.

## Installed-package acceptance

[Installed-wheel acceptance](installed-wheel-acceptance.md) checks Python 3.12/3.13
runtime-only installs, the real API entry point/assets, controlled source planning
and compilation, unconfigured-worker results and installed backup/recovery. Reports
and wheel provenance are archived by CI. Application-container execution remains
in the separate Docker fixtures; clean-host worker/security-profile acceptance and
independent known-defect validation above remain open.

## Implemented recovery tooling

Private PostgreSQL create/verify/restore tooling is documented in
[database backup and recovery](database-backup.md). It preserves worker holds and audits,
requires stopped-worker assertions and restores only into a new file. Its tests cover
actual owner downloads after recovery, committed WAL contents, checksum/permission
failures and interrupted publication. This does not close the clean-host deployment,
external-resource reconciliation or operator recovery-acceptance gates above.

## Work order

| Dates | Acceptance focus |
| --- | --- |
| Dec 22–24 | Supported form-test generation and complete workflow gap review |
| Dec 25–26 | End-to-end execution, evidence and recovery fixes |
| Dec 27–28 | Frontend completion for implemented capabilities |
| Dec 29 | Deployment/configuration documentation and reproducible demo |
| Dec 30–31 | Release-candidate verification, blocker fixes and release preparation |

Broader runtimes, arbitrary workflow inference, custom controls, deployed-URL
intake and remembered credential vaults remain follow-up
scope. Do not describe the supported-profile release as a general production
service until its separate production gates are verified.

## Offline result handoff

[Execution reports](execution-reports.md) provide owner-only standalone HTML for
latest or historical attempts, including outcome observations and original evidence
metadata. They preserve missing outcomes, cleanup holds and retention state without
exporting raw captures or temporary links. Metadata still requires review before
sharing; this is not a public redaction service or a production sandbox sign-off.

## Deployment health semantics

[API readiness](api-readiness.md) separates public process liveness from owner-only
readability of the existing private storage. Missing/locked/incompatible storage
returns an unavailable observation without initialization or repair. Fresh-wheel
HTTP and packaged Docker checks cover these semantics; deployment-specific write,
capacity, network, TLS, worker and independent sandbox acceptance remain open.


## Workspace engine coverage

[Workspace browser compatibility](workspace-browser-compatibility.md) adds the
same eleven trusted-workspace scenarios in Firefox and WebKit alongside Chromium,
with actual engine/version results archived in CI. This narrows the cross-browser
workflow gap. Native Safari, real-device and full accessibility/deployment acceptance
remain open; generated application runners remain Chromium-only.

## Verified deployment handoff

[API release bundles](release-bundles.md) package the exact wheel, locked runtime
requirements, manifest/verifier and revision-pinned installation/recovery instructions.
Fresh-wheel CI installs those verified files on Python 3.12/3.13. This closes the
manual wheel/requirements handoff gap without activating a service or claiming
production readiness, cross-version migration or independent artifact authorship.

## Same-revision candidate evidence

The [release-review command](release-candidate-review.md) checks install bundles,
three-engine workspace reports, known-defect calibration, real execution captures
and recovery proofs against one source revision and records their identities together.
A passing index preserves the known benchmark miss and every operator/security gate;
it never authorizes a release or deploys the application.
