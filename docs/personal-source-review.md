# Personal source review

Signed-in users can select **Review source** beside an owned public repository plan. The screen loads the saved review without fetching GitHub or changing proposals. **Analyze pinned source** explicitly reads the plan's saved commit and replaces its analysis and deterministic proposal revision.

Review selected files, omission warnings, citations, redacted excerpts and expected behavior. Only proposals supported by the platform compiler can be selected. Choose one to 25 checks and confirm the evidence review before **Save reviewed plan**. Compilation creates a separate plan under the same verified owner. No repository commands or tests run during this workflow. Download the new plan's bundle from the personal plan list.

Re-analysis in another tab invalidates an older selection. A stale compile returns a conflict without saving a partial plan; use **Reload saved review**, select checks again and confirm the current evidence. Closing the review or signing out removes its source excerpts and selections from the page.

## API

All routes require a bearer identity verified online against the configured Supabase project. HTTP Basic credentials and client-supplied owner IDs never select a tenant.

| Method | Route | Behavior |
| --- | --- | --- |
| GET | `/api/v2/runs/{run_id}/source-review` | One saved analysis/proposals/compiler-preview snapshot |
| POST | `/api/v2/runs/{run_id}/source-review` | Empty JSON object; bounded commit-pinned source analysis |
| POST | `/api/v2/runs/{run_id}/compile` | Existing `CompilationRequest`: analysis ID, proposal digest, case IDs and explicit review confirmation |

Writes share the existing `TESTATLAS_TENANT_PLAN_CREATION_ENABLED` opt-in and same-origin checks. Read-only mode can display stored reviews. Unknown and foreign runs return not-found responses without contacting GitHub. Private source review is not exposed by these personal routes; the existing operator workflow retains request-only GitHub credentials.

The saved parent plan, analysis and proposals are read together in a repeatable-read, owner-scoped PostgreSQL transaction. The store validates their run, commit, repository and analysis references and proposal evidence binding. Compilation rechecks the analysis ID and proposal digest under the owner's transaction lock before inserting the child plan. A concurrent refresh either precedes the save and causes a conflict, or follows a save of the reviewed revision.

Source selection retains the existing eight-file, 24 KiB-per-file profile, four parallel reads and total GitHub deadline. Source bodies and upstream/storage error text are not reflected in API errors. The browser uses text nodes for repository-controlled content and discards late review responses after changing runs or signing out.

This slice derives proposals from supported source contracts and observations. Personal BYOK/AI generation, private repository access, execution, evidence controls and hosted-user acceptance remain separate follow-up work. Browser acceptance uses real disposable PostgreSQL with mocked Auth and GitHub; it does not claim a live hosted Supabase login or execution against arbitrary repositories.
