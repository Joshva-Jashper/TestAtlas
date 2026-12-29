# Personal source review

Signed-in users can select **Review source** beside an owned repository plan. The screen loads the saved review without fetching GitHub or changing proposals. **Analyze pinned source** explicitly reads the plan's saved commit and replaces its analysis and deterministic proposal revision.

Review selected files, omission warnings, citations, redacted excerpts and expected behavior. Only proposals supported by the platform compiler can be selected. Choose one to 25 checks and confirm the evidence review before **Save reviewed plan**. Compilation creates a separate plan under the same verified owner. No repository commands or tests run during this workflow. Download the new plan's bundle from the personal plan list.

Re-analysis in another tab invalidates an older selection. A stale compile returns a conflict without saving a partial plan; use **Reload saved review**, select checks again and confirm the current evidence. Closing the review or signing out removes its source excerpts and selections from the page.

## Private repositories

Select **Private** when creating a plan, enter the repository URL and a GitHub token with read access to that repository, then explicitly authorize the read. The token is used only for the request and cleared from the form before the request starts. TestAtlas saves the plan under the verified account; it does not save the GitHub token or establish a remembered connection.

An owned private plan uses the same review, citation and compilation screen. **Analyze pinned source** requires re-entering a token and consenting to save the source analysis. Viewing or compiling an existing saved review does not contact GitHub or require that token. A failed refresh preserves the last saved review; reload it to continue. Revoking GitHub access does not remove source already saved to the account.

Source requests use a separate, repository-scoped GitHub client with redirects disabled. Private plans retain their access classification through compilation and bundle export. Tokens never enter the shared public client, stored plans, source reviews or bundles. This personal workflow does not offer private checkout or execution.

## Bring your own AI model

After loading a saved review, choose a registered **AI provider**, enter its exact model ID and a request-only provider key, and explicitly authorize sharing this saved analysis. The provider receives the bounded modules, facts and source evidence shown by the review, including private excerpts when the plan is private. GitHub credentials are not reused or sent to the model. The API key is cleared from the form before the request; changing providers also clears any unused key. Closing the review or signing out resets the form.

Provider selection uses the server's existing native OpenAI, Anthropic and Google adapters and registered OpenAI-compatible endpoints. Users cannot supply a destination URL through this form. Native Anthropic and Google adapters use their default API format; OpenAI-compatible adapters can select chat completions or Responses. A particular provider/model still needs to support the structured output profile; the UI does not promise every model will accept it.

**Generate AI proposals** replaces the saved proposals only after validating their citations and expected behavior against the saved analysis. It does not execute tests. Review the new expectations and confirm again before compiling. The key and source-sharing consent are not remembered between requests. Provider failures, oversized context and invalid output leave the saved review intact; use **Reload saved review** before trying again. Errors do not show provider responses or credentials.

Draft requests include the analysis ID and proposal digest the user reviewed. The API checks them before sending data to the provider and again under the owner's PostgreSQL write lock before saving. A newer analysis or proposal batch wins over an older request still waiting for its model response. Source refresh restores deterministic proposals; previous selections cannot compile against a replaced batch.

## API

All routes require a bearer identity verified online against the configured Supabase project. HTTP Basic credentials and client-supplied owner IDs never select a tenant.

| Method | Route | Behavior |
| --- | --- | --- |
| GET | `/api/v2/source-providers` | Verified account; registered provider IDs/protocols only, no endpoint URLs or credentials |
| POST | `/api/v2/runs/{run_id}/source-proposals` | Analysis ID, proposal digest, provider, model, API format, request-only key and strict source-sharing consent |
| POST | `/api/v2/private-repositories/runs` | Repository URL, request-only `github_token` and strict `allow_private_source: true` |
| POST | `/api/v2/runs/{run_id}/private-source-review` | Request-only token and consent; fresh bounded private source read |
| GET | `/api/v2/runs/{run_id}/source-review` | One saved analysis/proposals/compiler-preview snapshot |
| POST | `/api/v2/runs/{run_id}/source-review` | Empty JSON object; bounded commit-pinned source analysis |
| POST | `/api/v2/runs/{run_id}/compile` | Existing `CompilationRequest`: analysis ID, proposal digest, case IDs and explicit review confirmation |

Writes share the existing `TESTATLAS_TENANT_PLAN_CREATION_ENABLED` opt-in and same-origin checks. Read-only mode can display stored reviews. Unknown and foreign runs return not-found responses without contacting GitHub. The public source POST rejects private plans; private refreshes must use the credentialed route. Both saved public and private reviews use the same owner-scoped GET and compile routes.

The saved parent plan, analysis and proposals are read together in a repeatable-read, owner-scoped PostgreSQL transaction. The store validates their run, commit, repository and analysis references and proposal evidence binding. Compilation rechecks the analysis ID and proposal digest under the owner's transaction lock before inserting the child plan. A concurrent refresh either precedes the save and causes a conflict, or follows a save of the reviewed revision.

Source selection retains the existing eight-file, 24 KiB-per-file profile, four parallel reads and total GitHub deadline. Source bodies and upstream/storage error text are not reflected in API errors. The browser uses text nodes for repository-controlled content and discards late review responses after changing runs or signing out.

This slice derives proposals from supported source contracts and observations. Personal execution, evidence controls and hosted-user/provider acceptance remain separate follow-up work. Browser acceptance uses real disposable PostgreSQL with mocked Auth and GitHub; it does not claim a live hosted Supabase login or execution against arbitrary repositories.
