# Execution-only test credentials

Reviewed tests can use disposable UI login credentials and API bearer tokens. Values are supplied
for one execution, separately from the immutable plan, and must be supplied again for reruns. They
are not API-provider/BYOK keys. The selected target application receives these values intentionally;
use authorized disposable test accounts, never production credentials.

## UI login contracts

In `testatlas.ui.json`, replace a fill's literal `value` with a symbolic `secret_ref`. A fill must
have exactly one of these fields. Names use lowercase ASCII letters, digits and underscores,
begin with a letter, and contain at most 40 characters. Other actions cannot reference credentials.
Both ordered journeys and legacy action lists support references.

```json
{"action":"fill","locator":{"by":"label","name":"Password"},"secret_ref":"login_password"}
```

See [the login example](../examples/testatlas.auth.ui.json). Save it as `testatlas.ui.json` in the
target repository, adapt its controls/paths, then analyze and compile the reviewed flow. Only names
enter source facts, AI context, proposals and saved plans. No credential value belongs in a contract.
Password fields reject ordinary literal fills; they require a named credential supplied separately.
Locators remain exact and bounded. Login and subsequent checks share that test's browser context;
sessions are not reused by other tests or exported as storage state.

## API bearer tests

The OpenAPI compiler supports a single explicit `http` / `bearer` security scheme with an empty
scope list. It honors an operation's security override, including `security: []`. Such compiled
tests record `requires_bearer: true` and require a token at execution. Alternative/combined schemes,
OAuth flows, API keys, unresolved references and required request parameters/payloads remain blocked.
OpenAPI-compiled checks remain GET status and bounded JSON-shape checks. Separately declared
[API workflows](api-workflows.md) may use a bearer token for their reviewed mutations and cleanup.

An operator can also attach a bearer token to a selected API smoke check. That does not turn the
smoke expectation into a documented requirement. Tokens are mapped to exact saved API test IDs;
unknown IDs and UI IDs are rejected. Tokens are not attached to other API tests or browser contexts.
API redirects are not followed, including same-origin redirects, so a bearer header is not forwarded
to redirect targets. UI requests retain the existing initial-origin restriction.

## Dashboard and API

The execution panel lists required named UI values and per-API bearer fields, plus explicit consent.
Fields clear before submission; the application does not put values in URLs or browser storage.
The dashboard's password inputs are separate from the model-provider key inputs. Missing required
values fail before a worker is claimed; optional fields can be left empty for anonymous execution.

Authenticated `POST /api/v1/runs/{run}/executions` optionally accepts this body:

```json
{
  "allow_test_credentials": true,
  "values": {"login_user": "disposable-user", "login_password": "disposable-password"},
  "api_bearer": {"24-character-api-test-id": "disposable-token"}
}
```

Include exactly the UI reference names used by the plan; omit `values` for API-only tests. Omit
`api_bearer` for UI-only tests. Every API test marked `requires_bearer` needs a token. Up to ten UI
values and 25 API tokens are allowed; values are 1–4,096 printable characters, cannot be all whitespace,
and bearer tokens use the standard bounded token character set. Consent must be JSON `true`.
Credential-schema/binding/worker-capability errors return a generic 422 without echoing values or
dynamic map keys. Anonymous executions keep the existing body-less API. Existing authentication,
same-origin mutation protections, no-store responses, worker lease and cleanup checks still apply.

The standalone execution worker also accepts `--credentials-file /private/path.json` containing this
same body. Protect that operator-managed file, keep it outside repositories, and remove it when no
longer needed. Its contents are not copied to PostgreSQL or printed with the execution summary. Downloaded
bundles contain references only; secret-backed execution is supported through the hosted/standalone
worker, not automatic secret loading in an exported bundle.

## Container and evidence boundary

Credentials remain in service memory while the execution runs. After application readiness, the
Docker backend sends them over stdin to a mode-0600, exclusively created file in the test runner's
`/suite` tmpfs. Values are not Docker arguments, environment variables, image layers, source archives,
setup inputs or host temporary files. The application container shares the runner's network but
not its filesystem. Existing per-test contexts, offline network isolation and container cleanup remain
in effect. Unsupported execution backends reject credential-bearing requests rather than silently
dropping inputs. With no configured worker, the attempt records the existing blocker without sending
credentials to an application.

Any execution using credentials sets `restricted_evidence: true` for the entire attempt:

- No screenshots, traces, DOM inspection reports or raw request/response bodies are retained.
- Pytest detailed tracebacks/captured output are suppressed, and raw pytest JUnit is disabled.
- The host accepts structured results/observations only and regenerates a minimal JUnit report from
  validated IDs/statuses. Incoming raw captures are rejected. Dynamic JSON failure paths are omitted;
  UI failure steps must match the saved definition. The coordinator revalidates the same policy before
  atomically storing results.
- Statuses, HTTP codes, durations, completed steps and fixed error categories remain available. The
  dashboard explains why captures are absent; AI prioritization uses only those saved structured facts.

This deliberately reduces diagnostic detail. It is not image/text redaction or a promise that arbitrary
artifacts can be safely shared. Credential-bearing discovery runs are unsupported. Values are released
from task references after execution; Python does not guarantee memory zeroization. The runner file
exists until container removal, and unconfirmed cleanup retains the existing reconciliation hold.

Deploy behind HTTPS and keep request-body/proxy/debug logging disabled for credential endpoints.
Host/daemon administrators and the target application can access credentials within their trust
boundaries. A malicious application may retain submitted data until its resources are removed.
Independent production sandbox review, tenant isolation, encrypted reusable secret storage, OAuth/MFA,
session imports, credential rotation and richer API authentication remain future work.
