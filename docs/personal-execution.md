# Personal queued execution

Signed-in users can choose **Execution** next to an owned plan to view saved jobs, queue a supported public suite, request cancellation, inspect a saved result and download its evidence. Jobs load newest first in pages of 20; **Load older jobs** reaches earlier requests, including cancelled requests that never created a test attempt. The API derives the owner from the online-verified Supabase identity and uses that owner's PostgreSQL RLS boundary for every job, result and artifact lookup. Operator Basic credentials never select a personal workspace.

New admissions require `TESTATLAS_TENANT_EXECUTION_ENABLED=true` with complete Supabase database/Auth configuration. This flag is independent of plan creation and is off by default. Reads and cancellation remain available when new admissions are disabled. The tenant runtime still supports development/test only; enabling this flag is not production release approval.

Private/credentialed execution now has an opt-in [dedicated immediate-worker control API](personal-immediate-worker.md).
Its fixed owner, request-only inputs and reviewed admission are separate from this durable queue.
The account screen's immediate-execution form and proxy deployment acceptance remain follow-up work.

This queue supports public, credential-free plans with one to 25 tests. Private plans, application credentials and API bearer requirements cannot enter the durable queue. Requests accept only an empty JSON object; users cannot choose an owner, attach credentials, change commands or provide a replacement plan. Active submissions for the same saved plan reuse the same queued/running job. Admission checks the stored plan digest atomically and retains the existing per-owner limit of 100 active jobs.

## Assign the worker to the account

Use the existing dedicated execution worker's `--owner-id` argument with the participating Supabase user's verified UUID and `--queue`. Follow the [execution queue setup](execution-queue.md) and existing security/runner policy instructions. Provision a dedicated worker for each participating account; this change does not introduce a multi-owner dispatcher, discover users, impersonate them, launch containers from the API process or automatically start worker processes. The explicitly assigned worker uses the same owner-scoped store as the user's API requests. An owner B worker cannot claim owner A's queued rows.

The screen reports the account's queue-consumer observations. A missing consumer leaves pending jobs saved; a recent heartbeat does not establish runtime readiness or guarantee dispatch. Use **Refresh jobs** to check progress. There is no automatic polling, replay or lease stealing. A queued job is a request, not a result. Running cancellation sets a request flag; the worker remains responsible for stopping work and confirming cleanup. Cancelling a pending job marks it cancelled without execution.

**Refresh jobs** and successful queue/cancel changes restart at the newest page. Older loaded rows are saved observations and can become stale while a worker runs. Pagination never dispatches or replays a job. Each page validates the owned plan, job cursor and joined attempt identities in one read-only, repeatable-read PostgreSQL transaction. Creation time and job UUID break ordering ties; a new submission does not shift an existing cursor. Missing or foreign cursors receive the same not-found response. Inconsistent plans, job digests, timestamps or linked outcomes reject the entire page. No evidence BLOBs or worker leases are read or changed. Read pages and cancellation remain available when new admissions are disabled.

Loading older jobs moves keyboard focus to the first appended row. A failed page preserves the existing rows and cursor for retry. Closing execution, switching plans or signing out clears loaded pages; a refresh supersedes older in-flight page responses. Late responses cannot restore those rows or another account's screen.

## Execution history and explanations

The **Execution history** section lists saved attempts independently of queue jobs. This includes direct executions and older attempts that no longer appear among the latest 20 jobs. It shows start time, status, recorded outcome counts and evidence expiry. **Load older attempts** uses a bounded cursor; **Refresh history** starts again from the newest snapshot. A queued request without an attempt remains in the jobs list and is never counted as a test result.

Each page reads the owned parent plan, cursor, attempt records and retention flags within one repeatable-read PostgreSQL transaction. Tied timestamps use the attempt UUID as a deterministic ordering key. Cursors must belong to that same owned run; corrupt IDs, timestamps, commits, test references or successful-but-incomplete outcomes reject the whole page. The default page is 20, with an API limit of one to 50. Reads do not initialize storage policy, contact workers or read evidence BLOBs.

**Open attempt** opens the same result/evidence view even when no job references it. **Show explanation** derives observations and possible investigation checks from saved metadata. Possibilities are labelled **Unconfirmed** and recorded mismatches are not claimed as proven application bugs. No provider/model call, raw-capture interpretation or new execution takes place. Retained evidence links use the bearer-only personal API; purged evidence has no active explanation links.

**Download execution report** exports the existing standalone HTML metadata report. It uses one validated read snapshot, includes recorded outcomes and retention state, escapes repository-controlled text, and contains no scripts, raw captures, input payloads or temporary download grants. The report can still contain private repository names, check titles and paths; review it before sharing. Historical reports and explanations remain readable while new execution admissions are disabled.

The browser resets history cursors, result selections and explanations when switching runs or signing out. Late page, result, explanation and download responses cannot restore another account's screen. Private/credentialed immediate execution and broader storage administration remain follow-up work.

## Results and evidence

A job with an attempt opens **View result**, showing saved status, reason, phases, cleanup confirmation and individual test outcomes. Plans retain their proposal status; the UI does not turn queued, blocked or cancelled work into passed checks. The result API validates run, attempt, commit and test identities, outcome status expectations and complete successful suites before returning records. It refuses inconsistent stored identities.

Evidence downloads use bearer-authenticated requests and the existing owner/attempt scope, retention checks, metadata/size/SHA-256 verification and attachment-only response headers. Downloads do not create shareable capability links. Expired artifacts stay unavailable while saved outcomes remain visible. Evidence quota changes, recovery administration and private/credentialed immediate execution are separate follow-up work. Reviewed personal retention is described below.

| Method | Route | Purpose |
| --- | --- | --- |
| GET | `/api/v2/execution-status` | Owner-scoped queue observations and admission flag |
| POST | `/api/v2/runs/{run_id}/jobs` | Empty JSON; enqueue supported owned plan |
| GET | `/api/v2/runs/{run_id}/jobs?limit=20&before={job_id}` | Owned job page and `next_before`; cursor optional, limit one to 50 |
| GET | `/api/v2/runs/{run_id}/jobs/{job_id}` | Scoped job and associated attempt status |
| POST | `/api/v2/runs/{run_id}/jobs/{job_id}/cancel` | Empty JSON; cancel pending job or request running cancellation |
| GET | `/api/v2/runs/{run_id}/executions?limit=20&before={attempt_id}` | Owned paginated attempt summaries; cursor optional |
| GET | `/api/v2/runs/{run_id}/executions/{attempt_id}/explanation` | Evidence-derived observations and unconfirmed investigation options |
| GET | `/api/v2/runs/{run_id}/executions/{attempt_id}/report` | Script-free standalone HTML metadata report attachment |
| GET | `/api/v2/runs/{run_id}/executions/{attempt_id}` | Validated saved attempt and evidence expiry status |
| GET | `/api/v2/runs/{run_id}/executions/{attempt_id}/artifacts/{artifact_id}` | Owned, unexpired, integrity-checked attachment |

Mutations require a verified bearer and same-origin checks. Read paths use the observation store without initializing quotas or touching worker leases. Storage errors return fixed messages. The browser clears job/result DOM state on sign-out and discards late responses after changing plans, results or accounts.

Acceptance uses real disposable PostgreSQL, mocked Auth/GitHub and a controlled saved-result fixture for browser evidence downloads. API checks exercise the existing queue worker with an unconfigured backend to verify blocked results and cross-owner claim isolation. These checks do not claim new live Docker, hosted Supabase or arbitrary-repository execution acceptance; the existing container fixtures and release/security gates remain separate.


## Compare saved attempts

**Compare saved attempts** uses explicitly chosen baseline and current attempts from
the plan's loaded history. Load older history pages to extend the choices; no unseen
baseline is chosen automatically. Only terminal functional attempts are offered.
Selecting the same attempt on both sides disables comparison. Changing selections,
clearing, refreshing history, changing plans or signing out invalidates the displayed
comparison and any late response. Loading older pages preserves current selections.

The comparison reports new failures, recovered checks, unchanged pass/fail outcomes,
inconclusive observations, changed definitions, added/removed checks and ambiguous
matches. Only identical reviewed definitions with recorded passed/failed outcomes are
compared directly. Missing or skipped observations stay inconclusive; definition
changes are not treated as regressions. Counts, duration differences and cleanup flags
are recorded observations, not proof of defects, fixes, flakiness or performance change.

Baseline/current IDs, commits, snapshot digests and cleanup/credential-profile context
come from the saved records. Separate retention flags distinguish expired evidence
from no purge being recorded. Expired sides omit artifact links without changing saved
outcomes. **Open baseline result** and **Open current result** use the existing validated
result/evidence controls; downloads still independently check ownership, retention and
byte integrity at request time.

The bearer API is:

`GET /api/v2/runs/{run_id}/executions/{attempt_id}/comparison?baseline_attempt_id={id}`

An optional `baseline_run_id` supports another owned plan from the same repository.
The first UI slice selects attempts within one plan. Both plans must contain one to 25
functional tests and both attempts must be terminal and distinct. Discovery plans,
inconsistent IDs/commits/timestamps/outcomes, different repositories and unsupported
suites return a fixed conflict response. Missing and foreign runs/attempts return the
same not-found response; operator Basic credentials are not accepted.

Plans, attempts and retention flags are read in one owner-scoped, repeatable-read,
read-only PostgreSQL transaction. No worker, test, model call, source read, quota
initialization, storage repair, capability grant or evidence BLOB read occurs. Reads
remain available while new execution admissions are disabled. Comparison explanations
and retained artifact URLs use only bearer-protected personal routes.

Acceptance uses real disposable PostgreSQL and controlled browser fixtures. It covers
cross-owner/run pair isolation, definition changes, outcome identity corruption,
read-only behavior, retention changing between reads, expiry link removal, pagination,
selection/clear/reset controls, late responses and 320px overflow. It does not add hosted
Supabase or arbitrary-repository execution acceptance.


## Optional AI failure prioritization

After **Show explanation**, choose **Review AI prioritization** to inspect the failure
metadata context and any latest compatible saved ordering. Previewing does not contact
a model. The server provides a bounded context containing recorded facts and a closed
set of unconfirmed hypothesis IDs; raw screenshots, traces, logs and response bodies
are not loaded or sent. Fixed model instructions accompany that metadata. The privacy
filter rejects known credential patterns and oversized context; it is not a complete
secret scanner, so review private names/paths before authorizing sharing.

Choose a registered provider, its exact model ID and supported API format. Supply a
request-only provider key and explicitly authorize sharing the reviewed metadata.
Provider changes clear the key and sharing consent. Other input changes reset consent.
Submission clears the key and checkbox immediately; refreshing/changing/closing the
result or signing out clears any unsent key. No key or session is placed in persistent
browser storage. The server excludes credentials from saved rankings and rejects keys
aliased into model IDs, report metadata or provider output.

The model may order up to three existing hypotheses in each of up to ten scopes. It
must cite included observation/execution facts and cannot invent tests, hypotheses,
facts, prose, commands or tools. The existing one-request, token and time budgets
apply. Returned IDs are validated and bound to the report before storage. The screen
shows **AI prioritization — unconfirmed**, original hypothesis titles and cited facts.
No priority is a verified diagnosis, severity score, proven defect, fix or permission
to execute anything. Recorded outcomes and original explanations are unchanged.

The API uses verified bearer ownership and same-origin checks for submission:

| Method | Route | Purpose |
| --- | --- | --- |
| GET | `/api/v2/runs/{run_id}/executions/{attempt_id}/explanation/ai-context` | Review context and latest compatible saved ranking; no model call |
| POST | `/api/v2/runs/{run_id}/executions/{attempt_id}/explanation/ai` | Explicitly consented BYOK prioritization with `report_digest` |

POST accepts `provider`, `model`, `api_key`, `api_format`, literal boolean
`share_evidence_with_ai: true` and the reviewed `report_digest`. Arbitrary endpoints,
owner overrides, absent/coerced consent and stale digests are rejected before a model
request. Only terminal reports with existing failure hypotheses qualify. A final
owner-scoped write rechecks the saved digest so work completed against a changed report
cannot replace its priorities. Failed provider/budget/validation requests preserve any
previous compatible ranking. A changed report makes an old ranking unavailable until
reviewed again; only the latest ordering per attempt is stored.

Registered providers are shared with source drafting, including administrator-defined
compatible endpoints. Native providers use their default protocol; compatible providers
support the existing chat/responses selection. No server model key or new admission
flag is introduced. This operation uses the account's key and consent and is independent
of plan-creation/execution admission flags. No new tables or migrations are needed.

Reads retain the existing personal explanation/evidence boundary, and ranking lookup is
read-only. Cross-owner runs, attempts and saved ranking identities cannot be returned.
Storage and provider failures use fixed messages. Late preview or ranking responses
cannot restore a closed/replaced result. Closing the UI or losing the client connection
does not promise to undo an already authorized provider request or committed ranking.

Controlled PostgreSQL/browser acceptance covers ownership, strict consent, privacy and
revision checks, closed-list output validation, deadlines, adapter selection, stale
writes/rankings, storage/provider errors, key clearing, saved advisory rendering, late
responses and mobile overflow. It makes no claim of live provider quality, hosted
Supabase acceptance or model accuracy on real application defects.

## Personal evidence capacity

Open **Evidence capacity** in the signed-in workspace to inspect account-wide stored
artifact bytes, configured limit, available bytes, artifact count, policy revision and
observation time. Opening the panel or choosing **Refresh capacity** makes one read;
there is no polling. Values are exact bytes across all owned attempts. They describe
stored artifact payloads, not total database size, backups, metadata or runner output
budgets. The meter stops at the configured limit; exact used bytes and an over-limit
message remain visible when usage exceeds it.

`GET /api/v2/evidence-storage` requires the online-verified personal bearer identity.
It reads policy and aggregate byte lengths/counts within one owner-scoped,
repeatable-read, read-only PostgreSQL transaction. Raw captures are not fetched.
Neither query parameters nor operator Basic credentials can select a different owner.
Reads remain available when plan creation and execution admission are disabled.

The response contains `observed_at` and `capacity`. Capacity is `null` when this
account has no initialized policy; the screen states that explicitly and does not
invent a default quota. The assigned worker's existing initialization establishes
the policy. This endpoint never initializes policy, acquires a write lock, provisions
workers, changes limits or deletes artifacts. Quota changes remain operator tasks scoped to the same account UUID. Users may
review removal of eligible owned evidence through the personal retention flow below.

A full or over-limit policy can block later evidence writes while saved evidence and
outcomes remain retained. Available bytes do not reserve space or guarantee admission,
worker readiness or that a complete result bundle will fit. Refresh after execution
or operator maintenance to obtain another observation. Closing the panel clears its
contents; signing out also closes it. Pending responses cannot restore a closed panel
or another account's view. Failed or invalid refreshes remove old numbers and offer
an explicit retry instead of presenting stale capacity as current.

Acceptance covers real PostgreSQL owner isolation, uninitialized policy, exact byte
usage, full/over-limit limits, unchanged storage, read-only query behavior, fixed errors
and absence of personal mutation routes. Three-engine browser checks cover manual
refresh, attention/error recovery, late responses, sign-out/account switching and
320px overflow. Hosted Supabase and operator deployment acceptance remain separate.

## Reviewed personal evidence retention

A saved terminal result with retained captures offers **Remove old evidence**. Choose
a minimum age from 1 to 3650 whole days (default 30), then **Preview evidence removal**.
The read-only preview verifies the exact attempt/run, terminal-save age, confirmed
cleanup, absence of an active worker lease/job, complete file inventory, byte sizes
and SHA-256 integrity. It reads capture bytes internally to verify hashes but returns
only IDs, counts, bytes, age, timestamps and a review digest. Previewing never removes
files, changes quotas, initializes storage or acquires the owner write lock.

An eligible preview displays the exact attempt, artifact count, bytes and terminal
save time. Review these and explicitly check the removal authorization before choosing
**Remove reviewed evidence**. Changing the minimum age, re-previewing, closing the
panel/result, changing results/plans or signing out clears the confirmation. Late
preview/removal responses cannot restore a closed or replaced result. Fresh/blocked
attempts show a fixed eligibility explanation without an actionable review digest.

The verified-bearer API uses the saved attempt's owner scope:

| Method | Route | Purpose |
| --- | --- | --- |
| GET | `/api/v2/runs/{run_id}/executions/{attempt_id}/evidence-retention?minimum_age_days=30` | Read-only eligibility/metadata review |
| POST | `/api/v2/runs/{run_id}/executions/{attempt_id}/evidence-retention` | Explicitly confirmed exact-attempt removal |

POST accepts only `expected_digest` (the reviewed 64-character lowercase hex digest),
a strict integer `minimum_age_days` and literal boolean `confirm_removal: true`. It
requires a same-origin request and verified personal bearer; Basic credentials, owner
or attempt overrides, force options, keys and replacement payloads cannot authorize
removal. Missing/foreign run/attempt pairs return the same not-found response, even
if the evidence was already removed. Reads and removal remain available when new
plan/execution admissions are disabled.

The shared retention service rechecks run scope, full execution identity, eligibility,
current file hashes and the reviewed digest inside the same owner-serialized write
transaction that deletes the exact attempt's evidence rows and records its audit.
Changed age, clock, metadata, inventory or ownership blocks the operation. An audit
write failure rolls back the deletion. A committed removal cannot be replayed and
purged artifacts cannot be resurrected by resaving the attempt. No other attempt is
selected or removed; there is no batch, force or scheduled deletion option.

The UI refreshes the saved result, history and any open capacity panel after confirmed
removal. Original tests, outcomes, artifact metadata/hashes and failure observations
remain; evidence links disappear and authenticated downloads return 410. Existing
downloads, requests already reading bytes, PostgreSQL historical versions, replicas
and backups are separate. This is logical retention, not forensic erasure or backup
purge. A submitted removal may commit after the client closes/signs out or loses its
connection; refresh the saved result before retrying an unconfirmed request.

Acceptance uses disposable PostgreSQL and synthetic evidence, with controlled
Auth/GitHub traffic. It exercises owner/run isolation, strict confirmation, same-origin
checks, stale proofs/age, recent/active/unclean/corrupt attempts, rollback on audit
failure, preserved outcomes/other artifacts, expired downloads, readonly previews,
late responses after committed removal, confirmation clearing and mobile overflow.
Hosted Supabase/worker and wider release/security acceptance remain separate. Quota
editing, backup administration and automatic account lifecycle cleanup remain
operator/follow-up work.
