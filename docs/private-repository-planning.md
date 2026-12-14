# Request-only private repository planning

This increment adds authenticated private-repository intake and commit-pinned
source analysis. It does not add GitHub App/OAuth login, remembered credentials,
private checkout, private hosted execution or queued private jobs.

Use the same owner authentication as saved runs and explicitly opt in to private
source access. Supply a fine-grained GitHub token restricted to the selected
repository with **Metadata: read** and **Contents: read**, or an appropriately
restricted GitHub App access token. GitHub remains responsible for authorizing
its token; TestAtlas does not introspect or reduce the token's configured scopes.
The implementation makes GET requests only, constrained to the selected repository
under `https://api.github.com`, with normal TLS verification. See GitHub's
[contents permissions](https://docs.github.com/en/rest/repos/contents) and
[token guidance](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens).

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
and never placed in a URL, saved plan, SQLite record, export or execution request.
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
Private preflight, direct execution and durable queue entry are blocked before a
worker lease, source checkout or application container is created. Portable test
exports retain the private marker and contain no GitHub credential; they may still
contain private project/test metadata and must be handled accordingly.

Revoking a GitHub credential prevents future fetches. Already-authorized snapshots
remain in the owner's private store; GitHub revocation does not retroactively
remove those copies. Source snapshot retention, GitHub App connections, token
refresh, private checkout, tenant identity and dashboard credential-entry controls
remain future work.

Validation uses deterministic mocked GitHub responses, including valid private
reads, authorization/rate/redirect failures, credential echoes, repository mismatch,
client cleanup, reader cancellation and unchanged stored analysis after failures.
No real private repository or live GitHub credential is used by these checks.
