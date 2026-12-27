# Request-only private repository planning and execution

This increment adds authenticated private-repository intake and commit-pinned
source analysis, checkout and immediate execution. GitHub App/OAuth login, remembered
credentials and queued private jobs remain deferred.

Use the same owner authentication as saved runs and explicitly opt in to private
source access. Supply a fine-grained GitHub token restricted to the selected
repository with **Metadata: read** and **Contents: read**, or an appropriately
restricted GitHub App access token. GitHub remains responsible for authorizing
its token; TestAtlas does not introspect or reduce the token's configured scopes.
The implementation makes GET requests only, constrained to the selected repository
under `https://api.github.com`, with normal TLS verification. See GitHub's
[contents permissions](https://docs.github.com/en/rest/repos/contents) and
[token guidance](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens).

## Dashboard workflow

Open `/dashboard/runs`, select **Private** under **Repository visibility**, then supply the
repository URL, read-only GitHub token and access consent. The saved private run exposes the
same request-only token fields for analysis, setup checks, browser inspection and immediate
execution. Supply the token again for each action. Cancellation and review/compilation do not
need it. Private browser discovery starts an inspection immediately; a busy worker exposes a
saved draft link for retry. Background private execution and remembered tokens remain unsupported.
See [frontend workspace](frontend-workspace.md) for credential and navigation behavior.

## API workflow

```http
POST /api/v1/private-repositories/runs
Authorization: Basic ...
Content-Type: application/json

{
  "repository_url": "https://github.com/owner/private-repo",
  "github_token": "YOUR_REQUEST_ONLY_GITHUB_TOKEN",
  "allow_private_source": true
}
```

A successful response contains the saved run and `repository_access: "private"`.
Repository identity is verified and branch/setup/tree reads are pinned to the
resolved commit. This endpoint rejects public repositories; their existing public
intake flow remains available.

For source analysis, supply the credential again:

```http
POST /api/v1/runs/{run_id}/private-analysis
Authorization: Basic ...
Content-Type: application/json

{
  "github_token": "YOUR_REQUEST_ONLY_GITHUB_TOKEN",
  "allow_private_source": true
}
```

The existing source selector, file/byte/concurrency limits, blob-hash checks,
redaction and evidence-bound deterministic proposals apply. An expired/revoked
credential or failed source read does not replace the last saved analysis. Every selected
private source file must be readable within the profile; unavailable/oversized files
abort private analysis rather than being silently omitted. Owner
authentication continues to protect saved source, proposals, graphs and exports.
Sending private excerpts to an AI provider still requires the existing separate
BYOK source-transmission consent.

## Credential and access boundaries

Each operation creates a dedicated HTTP client. The token is held in the request
model and that client's authorization header, excluded from model serialization,
and never placed in a URL, saved plan, PostgreSQL record, export or execution request.
Both public and credentialed GitHub clients ignore environment proxy/netrc
credentials. Credentialed clients reject redirects, other API origins and other
repository paths. Header credentials are removed and the client is
closed on completion/failure. Parallel readers cancel and join their siblings on
failure or cancellation before the client exits. This is request-scoped handling,
not a promise of cryptographic RAM erasure.

Input/validation/upstream errors do not echo credentials. Literal occurrences of
the supplied authorization value in response JSON or decoded source files cause
rejection before persistence. This is not comprehensive secret discovery in all
source encodings. Do not log private request bodies or headers; deployment requires
TLS and appropriately configured logs. Token validation accepts bounded ASCII
header values, not one hard-coded GitHub token prefix.

Private access markers propagate into compiled tests and browser-discovery plans.
Compiled-plan persistence rejects access-scope changes relative to the source run.
Legacy public plans retain their prior serialization. Anonymous metadata inspection
rejects private metadata, and ordinary public analysis cannot read a private run.
Ordinary public preflight/execution endpoints reject private plans. Durable queue
entry remains blocked before a worker lease or application container is created. Portable test
exports retain the private marker and contain no GitHub credential; they may still
contain private project/test metadata and must be handled accordingly.

Revoking a GitHub credential prevents future fetches. Already-authorized snapshots
remain in the owner's private store; GitHub revocation does not retroactively
remove those copies. Source snapshot retention, GitHub App connections, token
refresh, tenant identity and dashboard credential-entry controls
remain future work.

Validation uses deterministic mocked GitHub responses, including valid private
reads, authorization/rate/redirect failures, credential echoes, repository mismatch,
client cleanup, reader cancellation and unchanged stored analysis after failures.
No real private repository or live GitHub credential is used by these checks.


## Immediate private preflight and execution

Supply the same credential/consent JSON again to
`POST /api/v1/runs/{run_id}/private-preflight` or
`POST /api/v1/runs/{run_id}/private-executions`. Both return 202 with an attempt;
poll the existing `/preflight` or `/executions/latest` endpoints. The existing
cancel endpoints, evidence views, cleanup reconciliation and worker policy apply.
A configured, approved sandbox worker and a supported ready setup are required.
Use a reviewed compiled plan ID to execute the reviewed tests.

The private execution envelope also accepts optional `test_credentials` with the
existing [test credential schema](test-credentials.md). GitHub checkout access and
application test credentials are separate inputs; reusing the literal GitHub token
as a test secret is rejected. Neither input is persisted in queue jobs. GitHub
credentials are never passed to the application or runner container.

A one-shot credential owner is bound to the saved repository and full commit SHA.
It fetches Git commit metadata, a complete recursive tree, and regular file blobs
from the selected repository's fixed GitHub API origin. Git tree hashes (including
names and modes) and decoded blob hashes/sizes are verified before producing a
normalized in-memory TAR. No repository files are extracted on the host; redirects,
symlinks, submodules, invalid paths and incomplete trees are rejected. The checkout
client closes and the credential owner is consumed before sandbox provisioning.
Rejected starts, unsupported setup, failure and cancellation discard pending access.

The initial private checkout profile allows at most **256 regular files**, **2 MiB
per file**, **16 MiB total decoded source**, and **5,000 tree entries**, with four
concurrent blob reads and a 30-second checkout deadline. Trees and blob response
bodies have independent byte caps. Larger repositories fail closed; partial source
is never executed. This conservative profile is not support for arbitrary GitHub
repositories, Git LFS materialization or dependency downloads from private registries.

Private runtime validation includes authenticated mock Git data and the real offline
Express/Docker fixture (with and without Redis). Only GitHub responses are mocked
in that fixture; installation, startup, Playwright UI/API checks and cleanup execute
in Docker. No live private repository credentials were available for validation.

For rendered UI discovery, use the combined
[`/private-browser-discovery` operation](live-browser-discovery.md#private-repository-inspection)
to create and start an inspection with request-only access, then import its evidence
and review/compile tests. Each subsequent execution requires fresh GitHub access.
Authorization/404, rate limit and checkout deadline errors now use the fixed reason
codes `private_source_unauthorized`, `private_source_rate_limited` and
`private_source_deadline`; other upstream failures retain `private_source_unavailable`.
