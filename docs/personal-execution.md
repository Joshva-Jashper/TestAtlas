# Personal queued execution

Signed-in users can choose **Execution** next to an owned plan to view its latest 20 jobs, queue a supported public suite, request cancellation, inspect a saved result and download its evidence. The API derives the owner from the online-verified Supabase identity and uses that owner's PostgreSQL RLS boundary for every job, result and artifact lookup. Operator Basic credentials never select a personal workspace.

New admissions require `TESTATLAS_TENANT_EXECUTION_ENABLED=true` with complete Supabase database/Auth configuration. This flag is independent of plan creation and is off by default. Reads and cancellation remain available when new admissions are disabled. The tenant runtime still supports development/test only; enabling this flag is not production release approval.

This queue supports public, credential-free plans with one to 25 tests. Private plans, application credentials and API bearer requirements cannot enter the durable queue. Requests accept only an empty JSON object; users cannot choose an owner, attach credentials, change commands or provide a replacement plan. Active submissions for the same saved plan reuse the same queued/running job. Admission checks the stored plan digest atomically and retains the existing per-owner limit of 100 active jobs.

## Assign the worker to the account

Use the existing dedicated execution worker's `--owner-id` argument with the participating Supabase user's verified UUID and `--queue`. Follow the [execution queue setup](execution-queue.md) and existing security/runner policy instructions. Provision a dedicated worker for each participating account; this change does not introduce a multi-owner dispatcher, discover users, impersonate them, launch containers from the API process or automatically start worker processes. The explicitly assigned worker uses the same owner-scoped store as the user's API requests. An owner B worker cannot claim owner A's queued rows.

The screen reports the account's queue-consumer observations. A missing consumer leaves pending jobs saved; a recent heartbeat does not establish runtime readiness or guarantee dispatch. Use **Refresh jobs** to check progress. There is no automatic polling, replay or lease stealing. A queued job is a request, not a result. Running cancellation sets a request flag; the worker remains responsible for stopping work and confirming cleanup. Cancelling a pending job marks it cancelled without execution.

## Results and evidence

A job with an attempt opens **View result**, showing saved status, reason, phases, cleanup confirmation and individual test outcomes. Plans retain their proposal status; the UI does not turn queued, blocked or cancelled work into passed checks. The result API validates run, attempt, commit and test identities, outcome status expectations and complete successful suites before returning records. It refuses inconsistent stored identities.

Evidence downloads use bearer-authenticated requests and the existing owner/attempt scope, retention checks, metadata/size/SHA-256 verification and attachment-only response headers. Downloads do not create shareable capability links. Expired artifacts stay unavailable while saved outcomes remain visible. Evidence quota changes, purge/recovery administration, full execution-history pagination, private/credentialed immediate execution and broader result comparisons are separate follow-up work.

| Method | Route | Purpose |
| --- | --- | --- |
| GET | `/api/v2/execution-status` | Owner-scoped queue observations and admission flag |
| POST | `/api/v2/runs/{run_id}/jobs` | Empty JSON; enqueue supported owned plan |
| GET | `/api/v2/runs/{run_id}/jobs` | Latest 20 owned jobs |
| GET | `/api/v2/runs/{run_id}/jobs/{job_id}` | Scoped job and associated attempt status |
| POST | `/api/v2/runs/{run_id}/jobs/{job_id}/cancel` | Empty JSON; cancel pending job or request running cancellation |
| GET | `/api/v2/runs/{run_id}/executions/{attempt_id}` | Validated saved attempt and evidence expiry status |
| GET | `/api/v2/runs/{run_id}/executions/{attempt_id}/artifacts/{artifact_id}` | Owned, unexpired, integrity-checked attachment |

Mutations require a verified bearer and same-origin checks. Read paths use the observation store without initializing quotas or touching worker leases. Storage errors return fixed messages. The browser clears job/result DOM state on sign-out and discards late responses after changing plans, results or accounts.

Acceptance uses real disposable PostgreSQL, mocked Auth/GitHub and a controlled saved-result fixture for browser evidence downloads. API checks exercise the existing queue worker with an unconfigured backend to verify blocked results and cross-owner claim isolation. These checks do not claim new live Docker, hosted Supabase or arbitrary-repository execution acceptance; the existing container fixtures and release/security gates remain separate.
